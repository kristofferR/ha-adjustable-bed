"""Tests for support bundle generation and enriched diagnostics."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import async_migrate_entry
from custom_components.adjustable_bed.adapter import AdapterSelectionResult
from custom_components.adjustable_bed.app_state_store import app_state_store
from custom_components.adjustable_bed.ble_diagnostics import (
    MAX_DIAGNOSTIC_QUERY_PREEMPTIONS,
    BLEDiagnosticRunner,
    CharacteristicInfo,
    DiagnosticReport,
    ServiceInfo,
)
from custom_components.adjustable_bed.const import (
    BED_TYPE_KEESON,
    BED_TYPE_LEGGETT_GEN2,
    BED_TYPE_LEGGETT_OKIN,
    BED_TYPE_LINAK,
    BED_TYPE_OKIN_CST,
    BED_TYPE_OKIN_RF_ECO_BT,
    BED_TYPE_OKIN_UUID,
    BED_TYPE_SLEEP_NUMBER,
    BED_TYPE_SMART_ZONE_BED,
    CONF_BED_TYPE,
    CONF_BLE_BOND_ESTABLISHED,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_HAS_MASSAGE,
    CONF_MOTOR_COUNT,
    CONF_PAIR_CHILDREN,
    CONF_PAIR_ID,
    CONF_PAIR_MODE,
    CONF_PREFERRED_ADAPTER,
    CONF_PROTOCOL_VARIANT,
    CONF_SIDE,
    DEVICE_INFO_CHARS,
    DOMAIN,
    LINAK_CONTROL_SERVICE_UUID,
    NORDIC_DFU_SERVICE_UUID,
    OKIMAT_SERVICE_UUID,
    OKIMAT_WRITE_CHAR_UUID,
    OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
    OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID,
    PAIR_MODE_SEPARATE_ADDRESS,
    SLEEP_NUMBER_AUTH_CHAR_UUID,
    SOLACE_SERVICE_UUID,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.profile_id import PROFILE_RESOLVER_VERSION
from custom_components.adjustable_bed.profiles import smart_zone_bed
from custom_components.adjustable_bed.redaction import redact_sleep_number_sessions
from custom_components.adjustable_bed.support_bundle import (
    _build_evidence_summary,
    _build_nearby_device_inventory,
    _build_pairing_assessment,
    _build_scanner_status,
    generate_support_bundle,
    save_support_bundle,
)


@pytest.mark.parametrize("detected_bed_type", [BED_TYPE_SLEEP_NUMBER, None])
def test_sleep_number_bundle_redacts_session_bytes_but_keeps_failure_evidence(detected_bed_type):
    session = "112233445566778899aabbccddeeff00"
    report = {
        "detection": {"bed_type": detected_bed_type},
        "integration": {"bed_type": BED_TYPE_SLEEP_NUMBER},
        "gatt_services": [{"characteristics": [{
            "uuid": SLEEP_NUMBER_AUTH_CHAR_UUID,
            "read_result": {"hex": session, "length": 16, "ascii_preview": "secret"},
        }]}],
        "notifications": [{"data_hex": session, "timestamp": "2026-09-22T10:00:00Z"}],
        "notification_summary": {"by_characteristic": {"status": {
            "count": 1,
            "observed_payload_lengths": [16],
            "top_repeated_payloads": [{"hex": session, "count": 1}],
            "ascii_previews": ["secret"],
        }}},
    }

    redact_sleep_number_sessions(report)

    assert session not in json.dumps(report)
    assert "secret" not in json.dumps(report)
    assert report["gatt_services"][0]["characteristics"][0]["read_result"] == {
        "hex": "**REDACTED**", "length": 16, "ascii_preview": None,
    }
    assert report["notifications"][0]["timestamp"] == "2026-09-22T10:00:00Z"
    assert report["notification_summary"]["by_characteristic"]["status"]["count"] == 1


class _FakeServices:
    """Simple BLE service collection for tests."""

    def __init__(self, services: list[MagicMock]) -> None:
        self._services = services

    def __iter__(self):
        return iter(self._services)

    def __len__(self) -> int:
        return len(self._services)

    def get_service(self, uuid: str) -> MagicMock | None:
        for service in self._services:
            if service.uuid == uuid:
                return service
        return None

    def get_characteristic(self, specifier: int | str) -> MagicMock | None:
        for service in self._services:
            for characteristic in service.characteristics:
                if specifier in (characteristic.handle, characteristic.uuid):
                    return characteristic
        return None


def _build_unknown_service_info(*, source: str, connectable: bool, rssi: int) -> MagicMock:
    """Create a mock BLE advertisement snapshot."""
    service_info = MagicMock()
    service_info.name = "HHC3611243CDEF"
    service_info.address = "AA:BB:CC:DD:EE:FF"
    service_info.rssi = rssi
    service_info.manufacturer_data = {65535: b"AT"}
    service_info.service_data = {"test": b"OK"}
    service_info.service_uuids = [SOLACE_SERVICE_UUID]
    service_info.source = source
    service_info.device = MagicMock(
        address="AA:BB:CC:DD:EE:FF",
        name="HHC3611243CDEF",
        details={"source": source, "props": {"Paired": True, "Trusted": False}},
    )
    service_info.connectable = connectable
    service_info.time = 1_700_000_000
    return service_info


def _build_nearby_service_info(
    *,
    address: str,
    name: str,
    source: str,
    rssi: int,
    service_uuids: list[str] | None = None,
    connectable: bool = True,
) -> SimpleNamespace:
    """Create a nearby-device advertisement for inventory tests."""
    return SimpleNamespace(
        address=address,
        name=name,
        source=source,
        rssi=rssi,
        connectable=connectable,
        service_uuids=service_uuids or [],
        manufacturer_data={},
        service_data={},
    )


def _build_reconnect_test_service() -> MagicMock:
    """Create a service whose second characteristic read drops the connection."""
    char_ok = MagicMock(
        uuid="0000ffe1-0000-1000-8000-00805f9b34fb",
        handle=33,
        properties=["read", "notify"],
        descriptors=[],
    )
    char_kill = MagicMock(
        uuid="0000ffe2-0000-1000-8000-00805f9b34fb",
        handle=35,
        properties=["read"],
        descriptors=[],
    )
    char_after = MagicMock(
        uuid="0000ffe3-0000-1000-8000-00805f9b34fb",
        handle=37,
        properties=["read"],
        descriptors=[],
    )
    return MagicMock(
        uuid="0000ffe0-0000-1000-8000-00805f9b34fb",
        handle=32,
        characteristics=[char_ok, char_kill, char_after],
    )


def _build_diagnostic_client(services: _FakeServices) -> MagicMock:
    """Create a mock BleakClient backed by the given service collection."""
    client = MagicMock()
    client.is_connected = True
    client.services = services
    client._backend = MagicMock(
        _device=MagicMock(details={"source": "proxy_1", "props": {"Paired": False}})
    )
    client.get_services = AsyncMock()
    client.read_gatt_char = AsyncMock()
    client.start_notify = AsyncMock()
    client.stop_notify = AsyncMock()
    client.disconnect = AsyncMock()
    return client


@pytest.mark.parametrize(
    ("services", "expected"),
    [
        ([], "No usable GATT services were captured."),
        ([{"characteristics": [{"notify_subscription": {"attempted": True, "success": False}}]}],
         "No BLE notification subscription succeeded."),
    ],
)
def test_capture_failure_warning_does_not_ask_for_remote_activity(services, expected):
    """Saving the failed captures from #633 must not imply working Bluetooth."""
    evidence = _build_evidence_summary(
        capture_duration=120,
        include_logs=False,
        recent_logs=[],
        diagnostic_report={"gatt_services": services},
        reproduction_command_trace=[],
        pairing={},
        bluetooth_info={},
        configured=False,
        controller={},
    )
    assert any(warning.startswith(expected) for warning in evidence["warnings"])
    assert not any("Operate the physical remote" in warning for warning in evidence["warnings"])
    assert evidence["complete"] is False


class TestBleDiagnosticsRunner:
    """Test enriched BLE diagnostics output."""

    @pytest.mark.parametrize("target_mode", ["unnamed", "advertised", "configured", "solaire", "other_bed"])
    async def test_bundle_redacts_pump_id_fragments_and_preserves_pressure(
        self, hass, caplog, enable_custom_integrations, target_mode,
    ):
        first, second = smart_zone_bed.NOTIFIERS
        other = "0000fff1-0000-1000-8000-00805f9b34fb"
        characteristics = [
            MagicMock(uuid=uuid, handle=handle, properties=["notify"], descriptors=[])
            for handle, uuid in enumerate((first, second, other), 33)
        ]
        for char in characteristics[:2]:
            char.properties.append("read")
        service = MagicMock(uuid=smart_zone_bed.SERVICE, handle=32, characteristics=characteristics)
        client = _build_diagnostic_client(_FakeServices([service]))
        client.mtu_size = 23
        read_tail = b"synthetic-read-tail\n"
        read_prefix = b"earlier-read-tail\n"
        read_frame = read_prefix + b"RBD>ID>read-secret\n"
        client.read_gatt_char.side_effect = lambda target: bytearray(
            read_tail if target.uuid == first else read_frame
        )
        info = _build_unknown_service_info(source="proxy_1", connectable=True, rssi=-55)
        if target_mode != "other_bed":
            info.name = info.device.name = "6ZONE-test" if target_mode == "advertised" else None
            info.service_uuids = [service.uuid]
        callbacks = {}
        pressure = b"RBD>SP>00003C1E20212223242526\n"
        initial_tail = b"synthetic-id-tail\n"
        mixed = initial_tail + b"RBD>ID>another-secret\n"
        binary = b"\xff\x00\x01"
        notifications = (
            (first, mixed),
            (second, pressure),
            (first, b"RET>DEVICE_I"),
            (second, b"D>private-"),
            (other, b"other payload\n"),
            (second, b"suffix\n"),
            (second, pressure),
            (first, binary),
        )

        async def subscribe(target, callback):
            callbacks[target.uuid] = callback
            if target.uuid == other:
                for uuid, payload in notifications:
                    data = bytearray(payload)
                    callbacks[uuid](target, data)
                    data.clear()

        client.start_notify.side_effect = subscribe
        coordinator = entry = None
        if target_mode in ("configured", "solaire"):
            bed_type = "saatva_solaire" if target_mode == "solaire" else BED_TYPE_SMART_ZONE_BED
            entry = MockConfigEntry(domain=DOMAIN, data={CONF_ADDRESS: info.address, CONF_BED_TYPE: bed_type})
            entry.add_to_hass(hass)
            controller = MagicMock(control_characteristic_uuid=second, diagnostic_read_exclusions=(), protocol_diagnostics={})
            controller._format_command_trace_payload.side_effect = lambda value: {"hex": value.hex()}
            coordinator = MagicMock(
                address=info.address, name="Test bed", entry=entry, client=client, controller=controller,
                bed_type=bed_type, is_connected=True, is_connecting=False,
                connection_source="proxy_1", connection_rssi=-55, disable_angle_sensing=False,
                adapter_details={}, pairing_diagnostics={}, position_data={}, connection_history={},
                connection_attempt_details=[], command_trace=[], command_timing={},
                async_pause_position_hydration=AsyncMock(),
            )

            async def execute_query(query, **kwargs):
                return await query(controller)

            def set_raw_callback(callback):
                if callback is not None:
                    for uuid, payload in notifications:
                        callback(uuid, payload)

            coordinator.async_execute_controller_query = AsyncMock(side_effect=execute_query)
            coordinator.set_raw_notify_callback.side_effect = set_raw_callback
        with (
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.get_service_info_snapshots_by_address",
                return_value=[(info, True)],
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.select_adapter",
                return_value=AdapterSelectionResult(
                    device=info.device, source="proxy_1", rssi=-55,
                    connectable=True, available_sources=["proxy_1 (RSSI: -55)"],
                ),
            ),
            patch("custom_components.adjustable_bed.ble_diagnostics.establish_connection",
                  return_value=client),
            caplog.at_level("DEBUG", logger="custom_components.adjustable_bed.ble_diagnostics"),
        ):
            report = await generate_support_bundle(
                hass, address=info.address, capture_duration=0, include_logs=True,
                coordinator=coordinator, entry=entry,
            )
        path = await hass.async_add_executor_job(save_support_bundle, hass, report, info.address)
        saved = await hass.async_add_executor_job(path.read_text)

        expected = notifications if target_mode == "other_bed" else (
            (first, bytes(len(initial_tail) - 1) + b"\nRBD>ID>" + bytes(14) + b"\n"),
            (second, pressure),
            (first, bytes(len(b"RET>DEVICE_I"))),
            (second, b"D>" + bytes(8)),
            (other, b"other payload\n"),
            (second, bytes(6) + b"\n"),
            (second, pressure),
            (first, binary),
        )
        assert [(n["characteristic"], n["data_hex"]) for n in report["notifications"]] == [
            (uuid, payload.hex()) for uuid, payload in expected
        ]
        chars = report["gatt_services"][0]["characteristics"]
        if target_mode == "other_bed":
            assert chars[0]["read_result"]["hex"] == read_tail.hex()
            assert chars[1]["read_result"]["hex"] == read_frame.hex()
            return
        assert chars[0]["read_result"]["hex"] == (bytes(len(read_tail) - 1) + b"\n").hex()
        assert chars[1]["read_result"]["hex"] == (
            bytes(len(read_prefix) - 1) + b"\nRBD>ID>" + bytes(11) + b"\n"
        ).hex()
        summary = report["notification_summary"]["by_characteristic"][second]
        assert pressure.decode().strip() in str(summary["ascii_previews"])
        assert any("Notification on" in row["message"] for row in report["recent_logs"])
        exports = saved + caplog.text
        for secret in (
            initial_tail.rstrip(), read_tail.rstrip(), read_prefix.rstrip(),
            b"private-", b"suffix", b"read-secret", b"another-secret",
        ):
            assert secret.hex() not in exports
            assert secret.decode() not in exports

    async def test_stalled_reads_preserve_gatt_and_notification_capture(self, hass):
        """Issue #633: an unanswered read must not consume the whole capture."""
        service = _build_reconnect_test_service()
        device_info_service = MagicMock(uuid="0000180a-0000-1000-8000-00805f9b34fb", characteristics=[])
        client = _build_diagnostic_client(_FakeServices([service, device_info_service]))
        cancelled = []
        manufacturer_uuid = DEVICE_INFO_CHARS["manufacturer_name"]
        read_value = b"\x01\x02"
        notify_value = b"\x03\x04"

        async def read(target):
            uuid = getattr(target, "uuid", target)
            if uuid in (service.characteristics[0].uuid, manufacturer_uuid):
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.append(uuid)
            return bytearray(read_value)

        async def notify(target, handler):
            handler(target, bytearray(notify_value))

        client.read_gatt_char.side_effect = read
        client.start_notify.side_effect = notify
        runner = BLEDiagnosticRunner(hass, "AA:BB:CC:DD:EE:FF", capture_duration=0)
        runner._client = client
        with patch("custom_components.adjustable_bed.ble_diagnostics.GATT_OPERATION_TIMEOUT", 0):
            services = await runner._enumerate_services()
            info = await runner._read_device_information()
            await runner._subscribe_to_notifications(services)
            await runner._unsubscribe_from_notifications(services)
        await asyncio.gather(*runner._background_tasks)

        assert len(services) == 2
        assert services[0].characteristics[0].read_error == "Read timed out after 0s"
        assert services[0].characteristics[1].read_result["hex"] == read_value.hex()
        assert info["manufacturer_name"] is None
        assert cancelled == [service.characteristics[0].uuid, manufacturer_uuid]
        assert services[0].characteristics[0].notify_subscription["success"] is True
        assert runner._notifications[0].data_hex == notify_value.hex()
        client.stop_notify.assert_awaited_once()

    async def test_total_read_budget_skips_reads_but_preserves_the_service_table(self, hass):
        service = _build_reconnect_test_service()
        client = _build_diagnostic_client(_FakeServices([service]))
        clock = SimpleNamespace(now=0.0)
        read_value = b"\x01\x02"

        async def read(target):
            clock.now = 31.0
            return bytearray(read_value)

        client.read_gatt_char.side_effect = read
        runner = BLEDiagnosticRunner(hass, "AA:BB:CC:DD:EE:FF", capture_duration=0)
        runner._client = client
        with patch(
            "custom_components.adjustable_bed.ble_diagnostics.time",
            SimpleNamespace(monotonic=lambda: clock.now),
        ):
            services = await runner._enumerate_services()
        assert len(services[0].characteristics) == 3
        assert services[0].characteristics[0].read_result["hex"] == read_value.hex()
        assert services[0].characteristics[1].read_error == "Skipped: diagnostic read budget exhausted"
        assert services[0].characteristics[2].read_error == "Skipped: diagnostic read budget exhausted"
        client.read_gatt_char.assert_awaited_once()

    async def test_stalled_notification_subscription_is_reported_and_cleanup_is_bounded(self, hass):
        service = _build_reconnect_test_service()
        client = _build_diagnostic_client(_FakeServices([service]))

        async def hang(*_args):
            await asyncio.Event().wait()

        client.start_notify.side_effect = hang
        client.stop_notify.side_effect = hang
        runner = BLEDiagnosticRunner(hass, "AA:BB:CC:DD:EE:FF", capture_duration=0)
        runner._client = client
        services = await runner._enumerate_services()
        with patch("custom_components.adjustable_bed.ble_diagnostics.GATT_OPERATION_TIMEOUT", 0):
            await runner._subscribe_to_notifications(services)
            await runner._unsubscribe_from_notifications(services)
        assert services[0].characteristics[0].notify_subscription["success"] is False
        assert services[0].characteristics[0].notify_subscription["error"] == "TimeoutError"
        assert any("Failed to subscribe" in error for error in runner._errors)

    async def test_diagnostic_query_retries_after_command_preemption(
        self,
        hass: HomeAssistant,
    ):
        """A responsive command must delay, not abort, support diagnostics."""
        coordinator = MagicMock()
        coordinator.client = MagicMock(is_connected=True)
        coordinator.controller = MagicMock()
        query_attempts = 0

        async def _execute_query(query_fn, **_kwargs):
            nonlocal query_attempts
            query_attempts += 1
            if query_attempts == 1:
                operation_task = asyncio.create_task(query_fn(coordinator.controller))
                operation_task.cancel()
                return await operation_task
            return await query_fn(coordinator.controller)

        coordinator.async_execute_controller_query = AsyncMock(side_effect=_execute_query)
        runner = BLEDiagnosticRunner(
            hass,
            "AA:BB:CC:DD:EE:FF",
            capture_duration=0,
            coordinator=coordinator,
        )
        runner._using_coordinator_connection = True

        async def _query() -> str:
            return "complete"

        assert await runner._async_execute_diagnostic_query(_query) == "complete"
        assert coordinator.async_execute_controller_query.await_count == 2
        assert coordinator.pause_disconnect_timer.call_count == 2

    async def test_diagnostic_query_bounds_repeated_command_preemption(
        self,
        hass: HomeAssistant,
    ):
        """Repeated commands eventually return control to report cleanup."""
        coordinator = MagicMock()
        coordinator.client = MagicMock(is_connected=True)
        coordinator.controller = MagicMock()

        async def _preempt_query(query_fn, **_kwargs):
            operation_task = asyncio.create_task(query_fn(coordinator.controller))
            operation_task.cancel()
            return await operation_task

        coordinator.async_execute_controller_query = AsyncMock(side_effect=_preempt_query)
        runner = BLEDiagnosticRunner(
            hass,
            "AA:BB:CC:DD:EE:FF",
            capture_duration=0,
            coordinator=coordinator,
        )
        runner._using_coordinator_connection = True

        async def _query() -> None:
            return None

        with pytest.raises(RuntimeError, match="repeatedly preempted"):
            await runner._async_execute_diagnostic_query(_query)

        assert (
            coordinator.async_execute_controller_query.await_count
            == MAX_DIAGNOSTIC_QUERY_PREEMPTIONS
        )
        assert coordinator.pause_disconnect_timer.call_count == MAX_DIAGNOSTIC_QUERY_PREEMPTIONS

    async def test_run_diagnostics_resumes_hydration_when_pause_raises(
        self,
        hass: HomeAssistant,
    ):
        """A partial hydration pause must be unwound when pausing raises."""
        coordinator = MagicMock()
        coordinator.async_pause_position_hydration = AsyncMock(
            side_effect=RuntimeError("pause failed")
        )
        coordinator.resume_position_hydration = MagicMock()

        with (
            patch(
                "custom_components.adjustable_bed.ble_diagnostics."
                "get_service_info_snapshots_by_address",
                return_value=[],
            ),
            pytest.raises(RuntimeError, match="pause failed"),
        ):
            await BLEDiagnosticRunner(
                hass,
                "AA:BB:CC:DD:EE:FF",
                capture_duration=0,
                coordinator=coordinator,
            ).run_diagnostics()

        coordinator.resume_position_hydration.assert_called_once_with()

    async def test_notification_cleanup_always_clears_raw_callback(
        self,
        hass: HomeAssistant,
    ):
        """Failed serialized cleanup must not retain the diagnostic runner."""
        coordinator = MagicMock()
        runner = BLEDiagnosticRunner(
            hass,
            "AA:BB:CC:DD:EE:FF",
            capture_duration=0,
            coordinator=coordinator,
        )
        runner._using_coordinator_connection = True
        runner._diagnostic_notifications_started = True

        with (
            patch.object(
                runner,
                "_async_execute_diagnostic_command",
                new=AsyncMock(side_effect=RuntimeError("authentication failed")),
            ),
            pytest.raises(RuntimeError, match="authentication failed"),
        ):
            await runner._unsubscribe_from_notifications([])

        coordinator.set_raw_notify_callback.assert_called_once_with(None)
        assert runner._diagnostic_notifications_started is False

    async def test_run_diagnostics_enriches_detection_gatt_and_notifications(
        self,
        hass: HomeAssistant,
        enable_custom_integrations,
    ):
        """Diagnostics should include detection, per-source advertisements, and summaries."""
        connectable_info = _build_unknown_service_info(
            source="proxy_1",
            connectable=True,
            rssi=-55,
        )
        fallback_info = _build_unknown_service_info(
            source="proxy_2",
            connectable=False,
            rssi=-70,
        )

        descriptor = MagicMock(uuid="00002902-0000-1000-8000-00805f9b34fb", handle=34)
        characteristic = MagicMock(
            uuid="0000ffe1-0000-1000-8000-00805f9b34fb",
            handle=33,
            properties=["read", "notify"],
            descriptors=[descriptor],
        )
        service = MagicMock(
            uuid="0000ffe0-0000-1000-8000-00805f9b34fb",
            handle=32,
            characteristics=[characteristic],
        )
        services = _FakeServices([service])

        client = MagicMock()
        client.is_connected = True
        client.services = services
        client._backend = MagicMock(
            _device=MagicMock(
                details={
                    "source": "proxy_1",
                    "props": {"Paired": True, "Trusted": False, "AddressType": "random"},
                }
            )
        )
        client.get_services = AsyncMock()

        async def _read_gatt_char(target):
            target_uuid = getattr(target, "uuid", target)
            if target_uuid == characteristic.uuid:
                return b"AT+INFO"
            if target_uuid == DEVICE_INFO_CHARS["manufacturer_name"]:
                return b"Acme\x00"
            if target_uuid == DEVICE_INFO_CHARS["model_number"]:
                return b"Base-1\x00"
            raise ValueError(f"unexpected read target {target_uuid}")

        async def _start_notify(target, handler):
            handler(MagicMock(), bytearray(b"OK"))

        client.read_gatt_char = AsyncMock(side_effect=_read_gatt_char)
        client.start_notify = AsyncMock(side_effect=_start_notify)
        client.stop_notify = AsyncMock()
        client.disconnect = AsyncMock()

        with (
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.get_service_info_snapshots_by_address",
                return_value=[(connectable_info, True), (fallback_info, False)],
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.select_adapter",
                new=AsyncMock(
                    return_value=AdapterSelectionResult(
                        device=connectable_info.device,
                        source="proxy_1",
                        rssi=-55,
                        connectable=True,
                        available_sources=["proxy_1 (RSSI: -55)", "proxy_2 (RSSI: -70)"],
                    )
                ),
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.establish_connection",
                new=AsyncMock(return_value=client),
            ) as establish,
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.bluetooth.async_scanner_count",
                return_value=2,
            ),
        ):
            report = await BLEDiagnosticRunner(
                hass,
                "AA:BB:CC:DD:EE:FF",
                capture_duration=0,
            ).run_diagnostics()

        assert establish.await_args.kwargs["use_services_cache"] is False
        assert report.detection["bed_type"] == "motosleep"
        assert report.detection["supported_match"] is True
        assert len(report.advertisements_by_source) == 2
        assert report.advertisement["selected_for_connection"] is True
        assert report.device["pairing"]["paired"] is True
        assert report.device["scanner_count"] == 2
        assert report.gatt_services[0]["handle"] == 32
        assert report.gatt_services[0]["characteristics"][0]["handle"] == 33
        assert report.gatt_services[0]["characteristics"][0]["descriptors"][0]["handle"] == 34
        assert (
            report.gatt_services[0]["characteristics"][0]["read_result"]["ascii_preview"]
            == "AT+INFO"
        )
        assert (
            report.gatt_services[0]["characteristics"][0]["notify_subscription"]["success"] is True
        )
        assert report.notifications[0]["data_hex"] == "4f4b"
        assert report.notification_summary["by_characteristic"][characteristic.uuid]["count"] == 1
        assert report.notification_summary["by_characteristic"][characteristic.uuid][
            "observed_payload_lengths"
        ] == [2]

    async def test_run_diagnostics_detects_okin_rf_eco_bt_from_gatt_signature(
        self,
        hass: HomeAssistant,
        enable_custom_integrations,
    ):
        """Diagnostics should identify OKIN RF ECO BT from connected GATT services."""
        service_info = MagicMock()
        service_info.name = "OKIN-050226"
        service_info.address = "AA:BB:CC:DD:EE:44"
        service_info.rssi = -64
        service_info.manufacturer_data = {}
        service_info.service_data = {}
        service_info.service_uuids = []
        service_info.source = "proxy_1"
        service_info.device = MagicMock(
            address="AA:BB:CC:DD:EE:44",
            name="OKIN-050226",
            details={"source": "proxy_1", "props": {"Paired": True}},
        )
        service_info.connectable = True
        service_info.time = 1_700_000_000

        okin_write = MagicMock(
            uuid=OKIMAT_WRITE_CHAR_UUID,
            handle=18,
            properties=["write"],
            descriptors=[],
        )
        css_write = MagicMock(
            uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID,
            handle=43,
            properties=["write"],
            descriptors=[],
        )
        services = _FakeServices(
            [
                MagicMock(
                    uuid=OKIMAT_SERVICE_UUID,
                    handle=12,
                    characteristics=[okin_write],
                ),
                MagicMock(
                    uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                    handle=35,
                    characteristics=[css_write],
                ),
            ]
        )

        client = MagicMock()
        client.is_connected = True
        client.services = services
        client._backend = MagicMock(
            _device=MagicMock(details={"source": "proxy_1", "props": {"Paired": True}})
        )
        client.get_services = AsyncMock()
        client.read_gatt_char = AsyncMock()
        client.start_notify = AsyncMock()
        client.stop_notify = AsyncMock()
        client.disconnect = AsyncMock()

        with (
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.get_service_info_snapshots_by_address",
                return_value=[(service_info, True)],
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.select_adapter",
                new=AsyncMock(
                    return_value=AdapterSelectionResult(
                        device=service_info.device,
                        source="proxy_1",
                        rssi=-64,
                        connectable=True,
                        available_sources=["proxy_1 (RSSI: -64)"],
                    )
                ),
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.establish_connection",
                new=AsyncMock(return_value=client),
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.bluetooth.async_scanner_count",
                return_value=1,
            ),
        ):
            report = await BLEDiagnosticRunner(
                hass,
                "AA:BB:CC:DD:EE:44",
                capture_duration=0,
            ).run_diagnostics()

        assert report.detection["bed_type"] == BED_TYPE_OKIN_RF_ECO_BT
        assert report.detection["supported_match"] is True
        assert "gatt_char:okin_smart_remote_css_write" in report.detection["signals"]

    @pytest.mark.parametrize(
        ("snapshot_name", "selected_device_name", "ble_model", "expected_bed_type"),
        [
            ("OKIN-441954", "OKIN-441954", None, BED_TYPE_OKIN_CST),
            ("OKIN-050226", "OKIN-050226", "MEGAMAT MBZ", BED_TYPE_OKIN_RF_ECO_BT),
            ("LP BED CONTROL", "LP BED CONTROL", None, BED_TYPE_LEGGETT_OKIN),
            (None, "LP BED CONTROL", None, BED_TYPE_LEGGETT_OKIN),
        ],
    )
    async def test_run_diagnostics_disambiguates_okin_dual_stack_by_name(
        self,
        hass: HomeAssistant,
        enable_custom_integrations,
        snapshot_name: str | None,
        selected_device_name: str,
        ble_model: str | None,
        expected_bed_type: str,
    ):
        """Diagnostics should combine the dual-stack signature with receiver identity."""
        service_info = MagicMock()
        service_info.name = snapshot_name
        service_info.address = "AA:BB:CC:DD:EE:55"
        service_info.rssi = -59
        service_info.manufacturer_data = {}
        service_info.service_data = {}
        service_info.service_uuids = [OKIMAT_SERVICE_UUID]
        service_info.source = "proxy_1"
        service_info.device = MagicMock(
            address="AA:BB:CC:DD:EE:55",
            name=snapshot_name,
            details={"source": "proxy_1", "props": {"Paired": True}},
        )
        service_info.connectable = True
        service_info.time = 1_700_000_000

        okin_write = MagicMock(
            uuid=OKIMAT_WRITE_CHAR_UUID,
            handle=19,
            properties=["read", "write"],
            descriptors=[],
        )
        css_write = MagicMock(
            uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID,
            handle=42,
            properties=["read", "write"],
            descriptors=[],
        )
        services = _FakeServices(
            [
                MagicMock(
                    uuid=OKIMAT_SERVICE_UUID,
                    handle=12,
                    characteristics=[okin_write],
                ),
                MagicMock(
                    uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                    handle=33,
                    characteristics=[css_write],
                ),
                MagicMock(
                    uuid=NORDIC_DFU_SERVICE_UUID,
                    handle=43,
                    characteristics=[],
                ),
            ]
        )

        client = MagicMock()
        client.is_connected = True
        client.services = services
        client._backend = MagicMock(
            _device=MagicMock(details={"source": "proxy_1", "props": {"Paired": True}})
        )
        client.get_services = AsyncMock()
        client.read_gatt_char = AsyncMock()
        client.start_notify = AsyncMock()
        client.stop_notify = AsyncMock()
        client.disconnect = AsyncMock()
        selected_device = MagicMock(
            address="AA:BB:CC:DD:EE:55",
            details={"source": "proxy_1", "props": {"Paired": True}},
        )
        selected_device.name = selected_device_name

        with (
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.get_service_info_snapshots_by_address",
                return_value=[(service_info, True)],
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.select_adapter",
                new=AsyncMock(
                    return_value=AdapterSelectionResult(
                        device=selected_device,
                        source="proxy_1",
                        rssi=-59,
                        connectable=True,
                        available_sources=["proxy_1 (RSSI: -59)"],
                    )
                ),
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.establish_connection",
                new=AsyncMock(return_value=client),
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.bluetooth.async_scanner_count",
                return_value=1,
            ),
            patch.object(
                BLEDiagnosticRunner,
                "_read_device_information",
                new=AsyncMock(
                    return_value={"model_number": ble_model} if ble_model is not None else {}
                ),
            ),
        ):
            report = await BLEDiagnosticRunner(
                hass,
                "AA:BB:CC:DD:EE:55",
                capture_duration=0,
            ).run_diagnostics()

        assert report.detection["bed_type"] == expected_bed_type
        assert report.detection["supported_match"] is True
        if expected_bed_type == BED_TYPE_OKIN_CST:
            assert "gatt_service:nordic_dfu" in report.detection["signals"]
        elif expected_bed_type == BED_TYPE_LEGGETT_OKIN:
            assert "name:leggett_okin" in report.detection["signals"]
        else:
            assert "device_info:model_number" in report.detection["signals"]

    def test_detection_preserves_configured_rf_eco_bt_without_device_info(
        self,
        hass: HomeAssistant,
    ):
        """An ambiguous support bundle should agree with its configured stair profile."""
        coordinator = MagicMock()
        coordinator.bed_type = BED_TYPE_OKIN_RF_ECO_BT
        coordinator.observed_ble_device_name = "OKIN-050226"
        coordinator.entry.data = {CONF_PROTOCOL_VARIANT: "auto"}
        gatt_services = [
            ServiceInfo(
                uuid=OKIMAT_SERVICE_UUID,
                characteristics=[
                    CharacteristicInfo(
                        uuid=OKIMAT_WRITE_CHAR_UUID,
                        handle=19,
                        properties=["write"],
                    )
                ],
            ),
            ServiceInfo(
                uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                characteristics=[
                    CharacteristicInfo(
                        uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID,
                        handle=42,
                        properties=["write"],
                    )
                ],
            ),
            ServiceInfo(uuid=NORDIC_DFU_SERVICE_UUID),
        ]
        runner = BLEDiagnosticRunner(
            hass,
            "AA:BB:CC:DD:EE:55",
            capture_duration=0,
            coordinator=coordinator,
        )

        detection = runner._build_detection_section(
            SimpleNamespace(name="OKIN-050226"),
            gatt_services,
        )

        assert detection["bed_type"] == BED_TYPE_OKIN_RF_ECO_BT
        assert "configured_profile:shared_okin_uuid" in detection["signals"]
        assert "device_info:model_number" not in detection["signals"]
        assert detection["confidence"] == 0.8

        coordinator.bed_type = BED_TYPE_OKIN_UUID
        model_detection = runner._build_detection_section(
            SimpleNamespace(name="OKIN-050226"),
            gatt_services,
            {"model_number": "OKIMAT 4 IPS/M"},
        )

        assert model_detection["bed_type"] == BED_TYPE_OKIN_UUID
        assert "device_info:model_number" in model_detection["signals"]
        assert "configured_profile:shared_okin_uuid" not in model_detection["signals"]
        assert model_detection["confidence"] == 0.95
        assert model_detection["ambiguous_types"] == []

        coordinator.entry.data = {CONF_PROTOCOL_VARIANT: "82620"}
        coordinator.observed_ble_device_name = "Jasper"
        rf_eco_bed_detection = runner._build_detection_section(
            SimpleNamespace(name="Jasper"),
            gatt_services,
            {"model_number": "RF eco BT"},
        )

        assert rf_eco_bed_detection["bed_type"] == BED_TYPE_OKIN_UUID
        assert "configured_profile:shared_okin_uuid" in rf_eco_bed_detection["signals"]
        assert "device_info:model_number" not in rf_eco_bed_detection["signals"]
        assert rf_eco_bed_detection["confidence"] == 0.8

    async def test_run_diagnostics_reconnects_after_mid_enumeration_disconnect(
        self,
        hass: HomeAssistant,
        enable_custom_integrations,
    ):
        """A disconnect during enumeration should reconnect and continue the capture."""
        connectable_info = _build_unknown_service_info(
            source="proxy_1",
            connectable=True,
            rssi=-55,
        )

        service1 = _build_reconnect_test_service()
        char_ok1, char_kill1, _char_after1 = service1.characteristics
        client1 = _build_diagnostic_client(_FakeServices([service1]))

        service2 = _build_reconnect_test_service()
        char_after2 = service2.characteristics[2]
        client2 = _build_diagnostic_client(_FakeServices([service2]))

        async def _read_gatt_char_1(target):
            target_uuid = getattr(target, "uuid", target)
            if target_uuid == char_ok1.uuid:
                return b"\x01"
            if target_uuid == char_kill1.uuid:
                client1.is_connected = False
                raise BleakError("")
            raise BleakError(f"unexpected read on client1: {target_uuid}")

        async def _read_gatt_char_2(target):
            target_uuid = getattr(target, "uuid", target)
            if target_uuid == char_after2.uuid:
                return b"\x02"
            raise BleakError(f"unexpected read on client2: {target_uuid}")

        async def _start_notify_2(target, handler):
            handler(MagicMock(), bytearray(b"OK"))

        client1.read_gatt_char = AsyncMock(side_effect=_read_gatt_char_1)
        client2.read_gatt_char = AsyncMock(side_effect=_read_gatt_char_2)
        client2.start_notify = AsyncMock(side_effect=_start_notify_2)

        establish_mock = AsyncMock(side_effect=[client1, client2])

        with (
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.get_service_info_snapshots_by_address",
                return_value=[(connectable_info, True)],
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.select_adapter",
                new=AsyncMock(
                    return_value=AdapterSelectionResult(
                        device=connectable_info.device,
                        source="proxy_1",
                        rssi=-55,
                        connectable=True,
                        available_sources=["proxy_1 (RSSI: -55)"],
                    )
                ),
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.establish_connection",
                new=establish_mock,
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.bluetooth.async_scanner_count",
                return_value=1,
            ),
        ):
            report = await BLEDiagnosticRunner(
                hass,
                "AA:BB:CC:DD:EE:FF",
                capture_duration=0,
            ).run_diagnostics()

        assert establish_mock.await_count == 2
        chars = report.gatt_services[0]["characteristics"]
        assert chars[0]["read_result"]["hex"] == "01"
        assert chars[1]["read_error"] == "BleakError"
        assert chars[2]["read_result"]["hex"] == "02"
        assert any("reconnecting" in error for error in report.errors)
        assert chars[0]["notify_subscription"]["success"] is True
        assert report.notifications[0]["data_hex"] == "4f4b"
        client2.stop_notify.assert_awaited()
        client2.disconnect.assert_awaited()

    async def test_run_diagnostics_degrades_gracefully_when_reconnect_fails(
        self,
        hass: HomeAssistant,
        enable_custom_integrations,
    ):
        """If the device cannot be reconnected, remaining steps are skipped with clear errors."""
        connectable_info = _build_unknown_service_info(
            source="proxy_1",
            connectable=True,
            rssi=-55,
        )

        service = _build_reconnect_test_service()
        char_ok, char_kill, _char_after = service.characteristics
        client = _build_diagnostic_client(_FakeServices([service]))

        async def _read_gatt_char(target):
            target_uuid = getattr(target, "uuid", target)
            if target_uuid == char_ok.uuid:
                return b"\x01"
            if target_uuid == char_kill.uuid:
                client.is_connected = False
                raise BleakError("")
            raise BleakError(f"unexpected read: {target_uuid}")

        client.read_gatt_char = AsyncMock(side_effect=_read_gatt_char)

        establish_mock = AsyncMock(
            side_effect=[client] + [BleakError("boom")] * 4,
        )

        with (
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.get_service_info_snapshots_by_address",
                return_value=[(connectable_info, True)],
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.select_adapter",
                new=AsyncMock(
                    return_value=AdapterSelectionResult(
                        device=connectable_info.device,
                        source="proxy_1",
                        rssi=-55,
                        connectable=True,
                        available_sources=["proxy_1 (RSSI: -55)"],
                    )
                ),
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.establish_connection",
                new=establish_mock,
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.bluetooth.async_scanner_count",
                return_value=1,
            ),
            # Skip the one-second wait between reconnect attempts.
            patch("custom_components.adjustable_bed.ble_diagnostics.asyncio.sleep"),
        ):
            report = await BLEDiagnosticRunner(
                hass,
                "AA:BB:CC:DD:EE:FF",
                capture_duration=0,
            ).run_diagnostics()

        chars = report.gatt_services[0]["characteristics"]
        assert chars[0]["read_result"]["hex"] == "01"
        assert chars[1]["read_error"] == "BleakError"
        assert chars[2]["read_error"] == "Skipped: connection lost during service enumeration"
        assert chars[0]["notify_subscription"]["attempted"] is False
        assert report.notifications == []
        assert any(error.startswith("Reconnect failed") for error in report.errors)
        assert any("Skipped notification capture" in error for error in report.errors)

    async def test_run_diagnostics_reconnects_via_coordinator_when_shared_connection_drops(
        self,
        hass: HomeAssistant,
        enable_custom_integrations,
    ):
        """Diagnostics reusing the coordinator connection should reconnect through it."""
        connectable_info = _build_unknown_service_info(
            source="proxy_1",
            connectable=True,
            rssi=-55,
        )

        service1 = _build_reconnect_test_service()
        char_ok1, char_kill1, _char_after1 = service1.characteristics
        client1 = _build_diagnostic_client(_FakeServices([service1]))

        service2 = _build_reconnect_test_service()
        char_after2 = service2.characteristics[2]
        client2 = _build_diagnostic_client(_FakeServices([service2]))

        coordinator = MagicMock()
        coordinator.async_pause_position_hydration = AsyncMock()
        coordinator.resume_position_hydration = MagicMock()
        coordinator.client = client1
        coordinator.is_connected = True
        coordinator.connection_source = "proxy_1"
        coordinator.connection_rssi = -55
        coordinator.disable_angle_sensing = False
        coordinator.adapter_details = {}
        coordinator.connection_history = {}
        coordinator.connection_attempt_details = []
        coordinator.command_trace = []

        async def _execute_query(query_fn, **kwargs):
            del kwargs
            return await query_fn(coordinator.controller)

        coordinator.async_execute_controller_query = AsyncMock(side_effect=_execute_query)
        coordinator.async_execute_controller_command = AsyncMock(side_effect=_execute_query)

        async def _read_gatt_char_1(target):
            target_uuid = getattr(target, "uuid", target)
            if target_uuid == char_ok1.uuid:
                return b"\x01"
            if target_uuid == char_kill1.uuid:
                # The drop clears the coordinator's client; auto-reconnect has
                # not fired yet when the next read comes around.
                client1.is_connected = False
                coordinator.client = None
                coordinator.is_connected = False
                raise BleakError("")
            raise BleakError(f"unexpected read on client1: {target_uuid}")

        async def _read_gatt_char_2(target):
            target_uuid = getattr(target, "uuid", target)
            if target_uuid == char_after2.uuid:
                return b"\x02"
            raise BleakError(f"unexpected read on client2: {target_uuid}")

        client1.read_gatt_char = AsyncMock(side_effect=_read_gatt_char_1)
        client2.read_gatt_char = AsyncMock(side_effect=_read_gatt_char_2)

        async def _coordinator_reconnect(reset_timer=True):
            coordinator.client = client2
            coordinator.is_connected = True
            return True

        coordinator.async_ensure_connected = AsyncMock(side_effect=_coordinator_reconnect)

        with (
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.get_service_info_snapshots_by_address",
                return_value=[(connectable_info, True)],
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.bluetooth.async_scanner_count",
                return_value=1,
            ),
        ):
            report = await BLEDiagnosticRunner(
                hass,
                "AA:BB:CC:DD:EE:FF",
                capture_duration=0,
                coordinator=coordinator,
            ).run_diagnostics()

        coordinator.async_ensure_connected.assert_awaited_once_with(reset_timer=False)
        chars = report.gatt_services[0]["characteristics"]
        assert chars[0]["read_result"]["hex"] == "01"
        assert chars[1]["read_error"] == "BleakError"
        assert chars[2]["read_result"]["hex"] == "02"
        assert any("reconnecting" in error for error in report.errors)
        coordinator.async_pause_position_hydration.assert_awaited_once_with()
        coordinator.resume_position_hydration.assert_called_once_with()
        assert coordinator.async_execute_controller_query.await_count == 4
        assert [
            call.kwargs["preemptible"]
            for call in coordinator.async_execute_controller_query.await_args_list
        ] == [True, True, False, False]
        coordinator.async_execute_controller_command.assert_not_awaited()
        assert coordinator.pause_disconnect_timer.call_count == 5
        coordinator.resume_disconnect_timer.assert_called_once()
        coordinator.set_raw_notify_callback.assert_called_with(None)
        client2.disconnect.assert_not_awaited()

    @pytest.mark.parametrize("requires_notification_channel", [False, True])
    async def test_run_diagnostics_initially_connects_through_coordinator(
        self,
        hass: HomeAssistant,
        enable_custom_integrations,
        requires_notification_channel: bool,
    ):
        """Configured diagnostics should use pairing and adapter logic from the coordinator."""
        service_info = _build_unknown_service_info(
            source="proxy_1",
            connectable=True,
            rssi=-58,
        )
        client = _build_diagnostic_client(_FakeServices([]))
        coordinator = MagicMock()
        coordinator.async_pause_position_hydration = AsyncMock()
        coordinator.resume_position_hydration = MagicMock()
        coordinator.client = None
        coordinator.is_connected = False
        coordinator.connection_source = None
        coordinator.connection_rssi = None
        coordinator.disable_angle_sensing = True
        coordinator.adapter_details = {}
        coordinator.connection_history = {}
        coordinator.connection_attempt_details = []
        coordinator.command_trace = []
        coordinator.controller = MagicMock(
            requires_notification_channel=requires_notification_channel
        )
        coordinator.controller.stop_notify = AsyncMock()
        coordinator.async_start_notify_for_diagnostics = AsyncMock()

        async def _execute_query(query_fn, **kwargs):
            del kwargs
            return await query_fn(coordinator.controller)

        coordinator.async_execute_controller_query = AsyncMock(side_effect=_execute_query)
        coordinator.async_execute_controller_command = AsyncMock(side_effect=_execute_query)

        async def _connect_through_coordinator(*, reset_timer):
            assert reset_timer is False
            coordinator.client = client
            coordinator.is_connected = True
            coordinator.connection_source = "proxy_1"
            coordinator.connection_rssi = -58
            return True

        coordinator.async_ensure_connected = AsyncMock(side_effect=_connect_through_coordinator)

        with (
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.get_service_info_snapshots_by_address",
                return_value=[(service_info, True)],
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.bluetooth.async_scanner_count",
                return_value=1,
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.select_adapter"
            ) as select_adapter,
        ):
            report = await BLEDiagnosticRunner(
                hass,
                service_info.address,
                capture_duration=0,
                coordinator=coordinator,
            ).run_diagnostics()

        coordinator.async_ensure_connected.assert_awaited_once_with(reset_timer=False)
        select_adapter.assert_not_called()
        assert report.device["connection_path"] == "coordinator_connected_for_diagnostics"
        assert report.device["actual_source"] == "proxy_1"
        coordinator.async_pause_position_hydration.assert_awaited_once_with()
        coordinator.resume_position_hydration.assert_called_once_with()
        assert coordinator.async_execute_controller_query.await_count == 4
        assert [
            call.kwargs["preemptible"]
            for call in coordinator.async_execute_controller_query.await_args_list
        ] == [True, True, False, False]
        coordinator.async_execute_controller_command.assert_not_awaited()
        assert coordinator.pause_disconnect_timer.call_count == 5
        coordinator.resume_disconnect_timer.assert_called_once()
        if requires_notification_channel:
            coordinator.async_start_notify_for_diagnostics.assert_not_called()
            coordinator.controller.stop_notify.assert_not_called()
        else:
            coordinator.async_start_notify_for_diagnostics.assert_awaited_once_with()
            coordinator.controller.stop_notify.assert_awaited_once_with()
        client.disconnect.assert_not_awaited()

    async def test_coordinator_attempts_are_retained_before_standalone_fallback(
        self,
        hass: HomeAssistant,
        enable_custom_integrations,
    ):
        """A successful raw fallback must not hide the configured connection failure."""
        service_info = _build_unknown_service_info(
            source="proxy_1",
            connectable=True,
            rssi=-61,
        )
        client = _build_diagnostic_client(_FakeServices([]))
        coordinator = MagicMock()
        coordinator.async_pause_position_hydration = AsyncMock()
        coordinator.resume_position_hydration = MagicMock()
        coordinator.client = None
        coordinator.is_connected = False
        coordinator.entry.data = {CONF_PREFERRED_ADAPTER: "proxy_1"}
        coordinator.adapter_details = {}
        coordinator.connection_history = {}
        coordinator.connection_attempt_details = [
            {
                "attempt": 1,
                "result": "failed",
                "error_category": "PAIRING FAILED",
            }
        ]
        coordinator.command_trace = []
        coordinator.async_ensure_connected = AsyncMock(return_value=False)

        with (
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.get_service_info_snapshots_by_address",
                return_value=[(service_info, True)],
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.select_adapter",
                new=AsyncMock(
                    return_value=AdapterSelectionResult(
                        device=service_info.device,
                        source="proxy_1",
                        rssi=-61,
                        connectable=True,
                        available_sources=["proxy_1 (RSSI: -61)"],
                    )
                ),
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.establish_connection",
                new=AsyncMock(return_value=client),
            ),
            patch(
                "custom_components.adjustable_bed.ble_diagnostics.bluetooth.async_scanner_count",
                return_value=1,
            ),
        ):
            report = await BLEDiagnosticRunner(
                hass,
                service_info.address,
                capture_duration=0,
                coordinator=coordinator,
            ).run_diagnostics()

        assert len(report.connection_attempt_details) == 2
        configured_attempt, fallback_attempt = report.connection_attempt_details
        assert configured_attempt["error_category"] == "PAIRING FAILED"
        assert configured_attempt["diagnostic_connection_path"] == "configured_coordinator"
        assert fallback_attempt["result"] == "connected"
        coordinator.async_pause_position_hydration.assert_awaited_once_with()
        coordinator.resume_position_hydration.assert_called_once_with()
        assert (
            fallback_attempt["diagnostic_connection_path"] == "standalone_after_coordinator_failure"
        )


class TestSupportBundle:
    """Test support bundle orchestration."""

    @pytest.mark.parametrize("configured", [False, True])
    async def test_every_bundle_exports_persisted_decisions_for_only_the_captured_address(
        self, hass, mock_config_entry, enable_custom_integrations, configured
    ):
        address = mock_config_entry.data[CONF_ADDRESS]
        history = [
            {
                "rule": "dismissed_rule",
                "decision": "dismissed",
                "source": "keep",
                "decided_at": "2026-10-07T00:00:00+00:00",
                "current": "richmat",
                "suggested": "octo",
                "choices": ["octo"],
                "previous_profile": {"bed_type": "richmat"},
                "selected_profile": {"bed_type": "richmat"},
            },
            {
                "rule": "accepted_rule",
                "decision": "accepted",
                "source": "configure",
                "decided_at": "2026-10-07T01:00:00+00:00",
                "current": "richmat",
                "suggested": "linak",
                "choices": ["linak"],
                "previous_profile": {"bed_type": "richmat"},
                "selected_profile": {"bed_type": "linak"},
            },
        ]
        await app_state_store(hass, address).async_write(
            "profile_recommendations",
            {
                "history": history,
                "dismissed_rule": True,
                "accepted_rule": True,
            },
        )
        await app_state_store(hass, "AA:BB:CC:DD:EE:00").async_write(
            "profile_recommendations",
            {
                "history": [{"rule": "unrelated_bed"}],
            },
        )
        # Simulate restart: neither an observer nor its in-memory store is required.
        hass.data[DOMAIN]["app_state_stores"].clear()
        diagnostic_report = DiagnosticReport(
            metadata={},
            device={"address": address},
            advertisement={},
            advertisements_by_source=[],
            detection={},
            gatt_services=[],
            gatt_summary={},
            device_information={},
            notifications=[],
            notification_summary={},
            adapter_details={},
            connection_history={},
            connection_attempt_details=[],
            command_trace=[],
            errors=[],
        )
        with (
            patch.object(
                BLEDiagnosticRunner,
                "run_diagnostics",
                new=AsyncMock(return_value=diagnostic_report),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.bluetooth.async_current_scanners",
                return_value=[],
            ),
        ):
            for target in (address, address.lower()):
                report = await generate_support_bundle(
                    hass,
                    address=target,
                    capture_duration=0,
                    include_logs=False,
                    entry=mock_config_entry if configured else None,
                )
                assert report["profile_recommendations"] == {
                    "history": history,
                    "legacy_dismissed_rules": [],
                }

    async def test_command_timing_uses_same_diagnostic_snapshot_as_trace(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        enable_custom_integrations,
    ) -> None:
        """Bundle timing and trace should come from one diagnostic snapshot."""
        del enable_custom_integrations
        captured_timing = {"scheduler": {"recent_records": [{"intent_id": "captured"}]}}
        diagnostic_report = DiagnosticReport(
            metadata={"version": "2.0"},
            device={"address": mock_config_entry.data[CONF_ADDRESS]},
            advertisement={},
            advertisements_by_source=[],
            detection={"bed_type": "linak", "supported_match": True},
            gatt_services=[],
            gatt_summary={"available": False, "service_count": 0},
            device_information={},
            notifications=[],
            notification_summary={"total_notifications": 0},
            adapter_details={},
            connection_history={},
            connection_attempt_details=[],
            command_trace=[{"intent_id": "captured"}],
            command_timing=captured_timing,
            errors=[],
        )
        coordinator = AdjustableBedCoordinator(hass, mock_config_entry)

        with (
            patch.object(
                BLEDiagnosticRunner,
                "run_diagnostics",
                new=AsyncMock(return_value=diagnostic_report),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.bluetooth.async_current_scanners",
                return_value=[],
            ),
        ):
            report = await generate_support_bundle(
                hass,
                address=mock_config_entry.data[CONF_ADDRESS],
                capture_duration=0,
                include_logs=False,
                coordinator=coordinator,
                entry=mock_config_entry,
            )

        assert report["command_timing"] == captured_timing
        assert report["command_trace"] == diagnostic_report.command_trace

    async def test_nearby_device_inventory_ranks_deduplicates_and_caps(
        self,
        hass: HomeAssistant,
        enable_custom_integrations,
    ):
        """Only the target and likely beds are listed; other devices are only counted."""
        del enable_custom_integrations
        nearby = [
            _build_nearby_service_info(
                address=f"02:00:00:00:00:{index:02X}",
                name=f"Nearby {index:02d}",
                source="proxy_1",
                rssi=-20 - index,
            )
            for index in range(35)
        ]
        nearby.extend(
            [
                _build_nearby_service_info(
                    address="AA:BB:CC:DD:EE:FF",
                    name="RC2 Left",
                    source="proxy_1",
                    rssi=-95,
                    service_uuids=[SOLACE_SERVICE_UUID],
                ),
                _build_nearby_service_info(
                    address="AA:BB:CC:DD:EE:FF",
                    name="RC2 Left",
                    source="proxy_2",
                    rssi=-40,
                    service_uuids=[SOLACE_SERVICE_UUID],
                ),
            ]
        )

        with patch(
            "custom_components.adjustable_bed.support_bundle.get_discovered_service_info",
            return_value=nearby,
        ):
            inventory = _build_nearby_device_inventory(
                hass,
                target_address="02:00:00:00:00:00",
            )

        assert inventory["limit"] == 30
        assert inventory["total_visible"] == 36
        assert inventory["included"] == 2
        assert inventory["truncated"] is False
        assert inventory["other_devices"] == 34
        assert [device["rank"] for device in inventory["devices"]] == [1, 2]
        # Other people's phones and watches never appear by name or address.
        assert "Nearby 05" not in json.dumps(inventory)
        assert "02:00:00:00:00:05" not in json.dumps(inventory)

        likely_bed = inventory["devices"][0]
        assert likely_bed["address"] == "AA:BB:CC:DD:EE:FF"
        assert likely_bed["detection"]["bed_type"] == "octo"
        assert likely_bed["detection"]["supported_match"] is True
        assert likely_bed["rssi"] == -40
        assert likely_bed["source_count"] == 2
        assert likely_bed["sources"][0]["source"] == "proxy_2"

        strongest_unknown = inventory["devices"][1]
        assert strongest_unknown["address"] == "02:00:00:00:00:00"
        assert strongest_unknown["is_target"] is True
        assert strongest_unknown["rssi"] == -20

    async def test_generate_support_bundle_raw_address_has_standard_sections(
        self,
        hass: HomeAssistant,
        enable_custom_integrations,
    ):
        """Raw-address bundles should keep configured-device sections empty but present."""
        diagnostic_report = DiagnosticReport(
            metadata={"version": "2.0"},
            device={
                "address": "AA:BB:CC:DD:EE:FF",
                "selected_source": "proxy_1",
                "actual_source": "proxy_1",
                "scanner_count": 2,
                "visible_sources": ["proxy_1", "proxy_2"],
                "non_connectable_fallback_used": False,
            },
            advertisement={"address": "AA:BB:CC:DD:EE:FF", "selected_for_connection": True},
            advertisements_by_source=[{"source": "proxy_1"}],
            detection={"bed_type": "linak", "supported_match": True},
            gatt_services=[{"uuid": LINAK_CONTROL_SERVICE_UUID}],
            gatt_summary={"available": True, "service_count": 1},
            device_information={"manufacturer_name": "Linak"},
            notifications=[],
            notification_summary={"total_notifications": 0, "by_characteristic": {}},
            adapter_details={},
            connection_history={},
            connection_attempt_details=[{"attempt": 1, "result": "connected"}],
            command_trace=[],
            errors=[],
        )

        with (
            patch.object(
                BLEDiagnosticRunner,
                "run_diagnostics",
                new=AsyncMock(return_value=diagnostic_report),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.bluetooth.async_current_scanners",
                return_value=[MagicMock(source="proxy_1", name="Proxy 1", scanning=True)],
            ),
        ):
            report = await generate_support_bundle(
                hass,
                address="AA:BB:CC:DD:EE:FF",
                capture_duration=0,
                include_logs=False,
            )

        assert report["target"]["mode"] == "target_address"
        assert report["metadata"]["report_version"] == "2.6"
        assert report["profile"] is None
        assert report["integration"]["configured_device"] is False
        assert report["integration"]["kaidi_product_id"] is None
        assert report["integration"]["kaidi_sofa_acu_no"] is None
        assert report["integration"]["kaidi_adv_type"] is None
        assert report["integration"]["kaidi_resolved_variant"] is None
        assert report["integration"]["kaidi_variant_source"] is None
        assert report["controller"]["initialized"] is False
        assert report["command_trace"] == []
        assert report["bluetooth"]["advertisements_by_source"] == [{"source": "proxy_1"}]
        assert report["bluetooth"]["nearby_devices"]["limit"] == 30
        assert report["bluetooth"]["nearby_devices"]["devices"] == []
        assert report["connection_attempt_details"][0]["result"] == "connected"

    async def test_generate_support_bundle_configured_device_without_coordinator_keeps_target(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        enable_custom_integrations,
    ):
        """Configured-device bundles should still identify the entry when setup is retrying."""
        del enable_custom_integrations
        diagnostic_report = DiagnosticReport(
            metadata={"version": "2.0"},
            device={
                "address": mock_config_entry.data["address"],
                "selected_source": "proxy_1",
                "actual_source": "proxy_1",
                "scanner_count": 1,
                "visible_sources": ["proxy_1"],
                "non_connectable_fallback_used": False,
            },
            advertisement={
                "address": mock_config_entry.data["address"],
                "selected_for_connection": True,
            },
            advertisements_by_source=[{"source": "proxy_1"}],
            detection={"bed_type": "linak", "supported_match": True},
            gatt_services=[{"uuid": LINAK_CONTROL_SERVICE_UUID}],
            gatt_summary={"available": True, "service_count": 1},
            device_information={"manufacturer_name": "Linak"},
            notifications=[],
            notification_summary={"total_notifications": 0, "by_characteristic": {}},
            adapter_details={},
            connection_history={},
            connection_attempt_details=[{"attempt": 1, "result": "connected"}],
            command_trace=[],
            errors=[],
        )

        with (
            patch.object(
                BLEDiagnosticRunner,
                "run_diagnostics",
                new=AsyncMock(return_value=diagnostic_report),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.bluetooth.async_current_scanners",
                return_value=[MagicMock(source="proxy_1", name="Proxy 1", scanning=True)],
            ),
        ):
            report = await generate_support_bundle(
                hass,
                address=mock_config_entry.data["address"],
                capture_duration=0,
                include_logs=False,
                coordinator=None,
                entry=mock_config_entry,
                device_id="retry-device-id",
            )

        assert report["target"]["mode"] == "configured_device"
        assert report["target"]["address"] == "AA:BB:CC:**:**:**"
        assert report["target"]["device_id"] == "retry-device-id"
        assert report["target"]["entry_id"] == mock_config_entry.entry_id
        assert report["target"]["title"] == "**REDACTED**"
        assert report["integration"]["entry_id"] == mock_config_entry.entry_id
        assert report["integration"]["address"] == "AA:BB:CC:**:**:**"
        assert report["controller"]["initialized"] is False
        assert report["command_trace"] == []

    async def test_pairing_section_distinguishes_marker_from_backend_bond(
        self,
        hass: HomeAssistant,
        enable_custom_integrations,
    ) -> None:
        """Bundles should expose persisted and backend bond state independently."""
        del enable_custom_integrations
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Smart Bed 22D8",
            data={
                CONF_ADDRESS: "08:3A:F2:1E:4B:7E",
                CONF_NAME: "Smart Bed 22D8",
                CONF_BED_TYPE: BED_TYPE_LEGGETT_GEN2,
                CONF_MOTOR_COUNT: 4,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
                CONF_BLE_BOND_ESTABLISHED: True,
            },
            unique_id="08:3A:F2:1E:4B:7E",
            entry_id="leggett_pairing_diagnostics",
        )
        entry.add_to_hass(hass)
        diagnostic_report = DiagnosticReport(
            metadata={"version": "2.0"},
            device={
                "address": "08:3A:F2:1E:4B:7E",
                "pairing": {
                    "paired": False,
                    "bonded": False,
                    "trusted": False,
                    "address_type": "public",
                },
            },
            advertisement={},
            advertisements_by_source=[],
            detection={"bed_type": BED_TYPE_LEGGETT_GEN2, "supported_match": True},
            gatt_services=[],
            gatt_summary={"available": False, "service_count": 0},
            device_information={},
            notifications=[],
            notification_summary={"total_notifications": 0, "by_characteristic": {}},
            adapter_details={},
            connection_history={},
            connection_attempt_details=[{"attempt": 1, "result": "failed"}],
            command_trace=[],
            errors=["Failed to connect"],
        )

        with (
            patch.object(
                BLEDiagnosticRunner,
                "run_diagnostics",
                new=AsyncMock(return_value=diagnostic_report),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.bluetooth.async_current_scanners",
                return_value=[],
            ),
        ):
            report = await generate_support_bundle(
                hass,
                address="08:3A:F2:1E:4B:7E",
                capture_duration=0,
                include_logs=False,
                coordinator=None,
                entry=entry,
                device_id="leggett-device-id",
            )

        pairing = report["pairing"]
        assert report["metadata"]["report_version"] == "2.6"
        assert pairing["required"] is True
        assert pairing["connection_gated_by_bond"] is True
        assert pairing["persisted_bond_marker"] is True
        assert pairing["runtime_bond_established"] is None
        assert pairing["diagnostic_backend"]["paired"] is False
        assert pairing["diagnostic_backend"]["bonded"] is False

    async def test_scanner_status_includes_esphome_proxy_runtime_and_slots(
        self,
        hass: HomeAssistant,
    ):
        """Proxy rows should expose firmware, API, availability, and BLE slot health."""
        runtime = SimpleNamespace(
            available=True,
            api_version=SimpleNamespace(major=1, minor=12),
            device_info=SimpleNamespace(
                name="bed_proxy",
                friendly_name="Bed Proxy",
                model="ESP32-C3",
                manufacturer="Espressif",
                esphome_version="2026.7.1",
                compilation_time="2026-07-10 12:00:00",
                project_name="esphome.bluetooth-proxy",
                project_version="1.0",
                bluetooth_mac_address="11:22:33:44:55:66",
                bluetooth_proxy_feature_flags=0x0F,
            ),
            bluetooth_device=SimpleNamespace(
                available=True,
                ble_connections_free=2,
                ble_connections_limit=3,
            ),
        )
        proxy_entry = MockConfigEntry(
            domain="esphome",
            title="Bed Proxy",
            data={},
            entry_id="esphome_proxy_entry",
        )
        proxy_entry.runtime_data = runtime
        proxy_entry.add_to_hass(hass)
        bluetooth_entry = MockConfigEntry(
            domain="bluetooth",
            title="Bed Proxy Bluetooth",
            data={
                "source": "11:22:33:44:55:66",
                "source_domain": "esphome",
                "source_model": "ESP32-C3",
                "source_config_entry_id": proxy_entry.entry_id,
                "source_device_id": "proxy-device-id",
            },
            unique_id="11:22:33:44:55:66",
        )
        bluetooth_entry.add_to_hass(hass)

        scanner = MagicMock()
        scanner.source = "11:22:33:44:55:66"
        scanner.name = "bed-proxy"
        scanner.scanning = True
        scanner.connectable = True
        scanner.connector = MagicMock()
        scanner.current_mode = "active"
        scanner.requested_mode = "active"
        scanner.connecting_count = 1
        scanner.connections_in_progress = MagicMock(return_value=1)
        scanner.connection_failures = MagicMock(return_value=2)
        scanner.details = {"source": scanner.source, "type": "ESPHomeScanner"}
        scanner.async_diagnostics = AsyncMock(
            return_value={
                "scanner_state": "running",
                "discovered_devices_and_advertisement_data": {"omitted": True},
            }
        )

        with patch(
            "custom_components.adjustable_bed.support_bundle.bluetooth.async_current_scanners",
            return_value=[scanner],
        ):
            rows = await _build_scanner_status(
                hass,
                [
                    {
                        "source": scanner.source,
                        "rssi": -71,
                        "connectable": True,
                        "selected_for_connection": True,
                    }
                ],
                address="AA:BB:CC:DD:EE:FF",
            )

        assert len(rows) == 1
        row = rows[0]
        assert row["scanner_type"] == "esphome_proxy"
        assert row["target_visible"] is True
        assert row["target_rssi"] == -71
        assert row["connections_in_progress"] == 1
        assert row["connection_failures"] == 2
        scanner.connection_failures.assert_called_once_with("AA:BB:CC:DD:EE:FF")
        assert row["diagnostics"] == {"scanner_state": "running"}
        proxy = row["esphome_proxy"]
        assert proxy["available"] is True
        assert proxy["api_version"] == {"major": 1, "minor": 12}
        assert proxy["device"]["esphome_version"] == "2026.7.1"
        assert proxy["device"]["pairing_supported"] is True
        assert proxy["bluetooth"]["connections_free"] == 2
        assert proxy["bluetooth"]["connections_limit"] == 3

    def test_pairing_and_evidence_call_out_stale_bond_and_missing_reproduction(
        self,
        hass: HomeAssistant,
        mock_config_entry,
    ):
        """Bundles should explain contradictory bond state and missing evidence."""
        hass.config_entries.async_update_entry(
            mock_config_entry,
            data={
                **mock_config_entry.data,
                CONF_BED_TYPE: BED_TYPE_OKIN_CST,
                CONF_PREFERRED_ADAPTER: "proxy_1",
                CONF_BLE_BOND_ESTABLISHED: True,
            },
        )
        diagnostics = {
            "detection": {"bed_type": BED_TYPE_OKIN_CST},
            "device": {
                "selected_source": "proxy_1",
                "actual_source": "proxy_1",
                "pairing": {"paired": None, "bonded": None},
            },
            "gatt_services": [
                {
                    "uuid": "0000180a-0000-1000-8000-00805f9b34fb",
                    "characteristics": [
                        {
                            "uuid": DEVICE_INFO_CHARS["model_number"],
                            "handle": 24,
                            "read_result": None,
                            "read_error": (
                                "Bluetooth GATT Error handle=24 error=5 "
                                "description=Insufficient authentication"
                            ),
                        }
                    ],
                }
            ],
            "command_trace": [{"command_origin": "query_config"}],
            "notification_summary": {"total_notifications": 0},
        }
        pairing = _build_pairing_assessment(
            diagnostics,
            entry=mock_config_entry,
            coordinator=SimpleNamespace(pairing_supported=True),
        )

        evidence = _build_evidence_summary(
            capture_duration=120,
            include_logs=True,
            recent_logs=[
                {
                    "timestamp": "2026-07-12T00:00:00+00:00",
                    "level": "INFO",
                    "name": "adjustable_bed",
                    "message": "Could not read /config/home-assistant.log: missing",
                }
            ],
            diagnostic_report=diagnostics,
            reproduction_command_trace=[],
            pairing=pairing,
            bluetooth_info={"scanners": []},
            configured=True,
            controller={"initialized": False},
        )

        assert pairing["status"] == "authentication_failed"
        assert pairing["configured_bond_conflicts_with_capture"] is True
        assert pairing["source"]["matches_preference"] is True
        assert evidence["command_trace_count"] == 1
        assert evidence["reproduction_command_trace_count"] == 0
        assert evidence["non_reproduction_command_trace_count"] == 1
        assert evidence["notification_count"] == 0
        assert evidence["log_capture_status"] == "unavailable"
        assert evidence["complete"] is False
        assert any("saved bond marker" in warning for warning in evidence["warnings"])
        assert any("No user command reproduction" in warning for warning in evidence["warnings"])

        raw_auth_failure = _build_pairing_assessment(
            {
                **diagnostics,
                "detection": {"bed_type": "linak"},
            },
            entry=None,
            coordinator=None,
        )
        assert raw_auth_failure["required"] is False
        assert raw_auth_failure["status"] == "not_required"
        assert raw_auth_failure["auth_gated_probe"]["authentication_errors"]

    async def test_coordinator_records_command_trace(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Integration-issued writes should be buffered for support bundles."""
        coordinator = AdjustableBedCoordinator(hass, mock_config_entry)
        await coordinator.async_connect()

        controller = coordinator.controller
        assert controller is not None

        await controller.write_command(b"\x01\x02", repeat_count=2, repeat_delay_ms=25)

        trace = coordinator.command_trace
        assert trace
        assert trace[-1]["payload"]["hex"] == "0102"
        assert trace[-1]["repeat_count"] == 2
        assert trace[-1]["repeat_delay_ms"] == 25
        assert trace[-1]["operation_name"] is None

        async def _user_command(active_controller):
            await active_controller.write_command(b"\x03\x04")

        await coordinator.async_execute_controller_command(_user_command)
        scheduled_trace = coordinator.command_trace[-1]
        terminal_record = coordinator._command_scheduler.recent_records[-1].as_dict()
        assert scheduled_trace["operation_name"] == "command"
        for key in (
            "intent_id",
            "kind",
            "group_id",
            "resources",
            "scheduler_strategy",
            "stop_epoch",
        ):
            assert scheduled_trace[key] == terminal_record[key]

        command_timing = coordinator.command_timing
        assert "last_command_start" not in command_timing
        assert "last_command_end" not in command_timing
        assert command_timing["protocol_operation_timing"]["last_started_at"]
        assert command_timing["protocol_operation_timing"]["last_finished_at"]
        assert command_timing["scheduler"]["recent_records"][-1] == terminal_record


class TestSupportBundleLoggingWarning:
    """A bundle without logs rarely explains a failure - say so immediately."""

    @staticmethod
    def _evidence_for_log_failure(reason: str, error: str) -> dict:
        return _build_evidence_summary(
            capture_duration=0,
            include_logs=True,
            recent_logs=[
                {
                    "timestamp": "2026-07-25T00:00:00+00:00",
                    "level": "INFO",
                    "name": "adjustable_bed",
                    "message": f"Could not read /config/home-assistant.log: {error}.",
                    "log_read_error": error,
                    "log_read_reason": reason,
                }
            ],
            diagnostic_report={"command_trace": [], "notification_summary": {}},
            reproduction_command_trace=[{"command_origin": "write_command"}],
            pairing={},
            bluetooth_info={"scanners": []},
            configured=True,
            controller={"initialized": True},
        )

    def test_evidence_warning_tells_the_user_how_to_enable_logging(self):
        """A missing log file is the case `logger:` actually fixes."""
        evidence = self._evidence_for_log_failure("missing", "[Errno 2] No such file or directory")

        assert evidence["log_capture_status"] == "unavailable"
        assert evidence["log_capture_reason"] == "missing"
        warning = next(w for w in evidence["warnings"] if "no log" in w)
        # `logger:` cannot create a missing log file, so it must not be advised
        # here either - the notification and the warning must not contradict.
        assert "logger:" not in warning
        assert "Enable debug logging" in warning
        assert "[Errno 2]" in warning

    def test_evidence_warning_does_not_blame_logging_for_a_read_error(self):
        """`logger:` cannot fix a permission problem, so it must not be advised."""
        evidence = self._evidence_for_log_failure("unreadable", "[Errno 13] Permission denied")

        assert evidence["log_capture_status"] == "unavailable"
        warning = next(w for w in evidence["warnings"] if "could not be read" in w)
        assert "[Errno 13] Permission denied" in warning
        assert "configuration.yaml" not in warning

    def test_proxy_entries_make_log_capture_available(self):
        """Proxy Bluetooth entries are usable logs even without HA memory entries."""
        evidence = _build_evidence_summary(
            capture_duration=0,
            include_logs=True,
            recent_logs=[],
            diagnostic_report={"command_trace": [], "notification_summary": {}},
            reproduction_command_trace=[{"command_origin": "write_command"}],
            pairing={},
            bluetooth_info={
                "scanners": [],
                "proxy_logs": [
                    {
                        "source": "proxy_1",
                        "status": "available",
                        "entries": [{"message": "GATT authentication failed"}],
                    }
                ],
                "pairing_proxy_logs": [
                    {"source": "proxy_1", "status": "unavailable", "reason": "not_connected", "entries": []}
                ],
            },
            configured=True,
            controller={"initialized": True},
        )

        assert evidence["log_capture_status"] == "available"
        assert evidence["recent_log_entry_count"] == 0
        assert evidence["proxy_log_entry_count"] == 1
        assert not any("No relevant" in warning for warning in evidence["warnings"])
        assert any("retained pairing attempt" in warning for warning in evidence["warnings"])

    async def test_notification_flags_a_bundle_generated_without_logs(
        self,
        hass: HomeAssistant,
        caplog: pytest.LogCaptureFixture,
    ):
        """The persistent notification is what the user actually reads."""
        from homeassistant.core import ServiceCall

        from custom_components.adjustable_bed.services import (
            handle_generate_support_bundle,
        )

        report = {
            "notifications": [],
            "evidence": {
                "log_capture_status": "unavailable",
                "log_capture_reason": "missing",
                "log_capture_error": "[Errno 2] No such file or directory",
                "warnings": [],
            },
        }
        created: list[tuple[str, str]] = []

        def _capture_notification(_hass, message, title=None, notification_id=None):
            created.append((str(title), message))

        call = ServiceCall(
            hass,
            DOMAIN,
            "generate_support_bundle",
            {"target_address": "AA:BB:CC:DD:EE:FF", "capture_duration": 5},
        )

        with (
            patch(
                "custom_components.adjustable_bed.support_bundle.generate_support_bundle",
                AsyncMock(return_value=report),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.save_support_bundle",
                MagicMock(return_value="/config/bundle.json"),
            ),
            patch(
                "custom_components.adjustable_bed.services.register_download",
                MagicMock(return_value="/api/download/bundle.json"),
            ),
            patch(
                "homeassistant.components.persistent_notification.async_create",
                _capture_notification,
            ),
            # Pin the pre-capture probe: otherwise the ambient config dir
            # decides whether a second (pre-capture) notification is raised, so
            # this count would pass locally and fail in CI.
            patch(
                "custom_components.adjustable_bed.support_report.async_check_log_file",
                AsyncMock(
                    return_value={
                        "available": True,
                        "reason": None,
                        "path": "/config/home-assistant.log",
                        "error": None,
                    }
                ),
            ),
            patch(
                "homeassistant.components.persistent_notification.async_dismiss",
                lambda *a, **k: None,
            ),
        ):
            await handle_generate_support_bundle(call)

        assert len(created) == 1
        title, message = created[0]
        assert title == "Adjustable bed: support bundle ready"
        assert "This bundle contains no logs" in message
        assert "Enable debug logging" in message
        # `logger:` only sets levels; it cannot create a missing log file.
        assert "logger:" not in message
        assert "[Errno 2] No such file or directory" in caplog.text

    async def test_notification_reports_a_read_error_instead_of_logger_advice(
        self,
        hass: HomeAssistant,
    ):
        """A permission problem must not be answered with a logger: snippet."""
        from homeassistant.core import ServiceCall

        from custom_components.adjustable_bed.services import (
            handle_generate_support_bundle,
        )

        report = {
            "notifications": [],
            "evidence": {
                "log_capture_status": "unavailable",
                "log_capture_reason": "unreadable",
                "log_capture_error": "[Errno 13] Permission denied",
                "warnings": [],
            },
        }
        created: list[str] = []

        call = ServiceCall(
            hass,
            DOMAIN,
            "generate_support_bundle",
            {"target_address": "AA:BB:CC:DD:EE:FF", "capture_duration": 5},
        )

        with (
            patch(
                "custom_components.adjustable_bed.support_bundle.generate_support_bundle",
                AsyncMock(return_value=report),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.save_support_bundle",
                MagicMock(return_value="/config/bundle.json"),
            ),
            patch(
                "custom_components.adjustable_bed.services.register_download",
                MagicMock(return_value="/api/download/bundle.json"),
            ),
            patch(
                "homeassistant.components.persistent_notification.async_create",
                lambda _hass, message, title=None, notification_id=None: created.append(message),
            ),
            # Pin the pre-capture probe: otherwise the ambient config dir
            # decides whether a second (pre-capture) notification is raised, so
            # this count would pass locally and fail in CI.
            patch(
                "custom_components.adjustable_bed.support_report.async_check_log_file",
                AsyncMock(
                    return_value={
                        "available": True,
                        "reason": None,
                        "path": "/config/home-assistant.log",
                        "error": None,
                    }
                ),
            ),
            patch(
                "homeassistant.components.persistent_notification.async_dismiss",
                lambda *a, **k: None,
            ),
        ):
            await handle_generate_support_bundle(call)

        assert len(created) == 1
        assert "[Errno 13] Permission denied" in created[0]
        assert "logger:" not in created[0]


class TestSupportBundlePreCaptureLogWarning:
    """The user must learn a bundle will be log-less before waiting for it."""

    @staticmethod
    def _report() -> dict:
        return {
            "notifications": [],
            "evidence": {
                "log_capture_status": "unavailable",
                "log_capture_reason": "missing",
                "log_capture_error": "[Errno 2] No such file or directory",
                "warnings": [],
            },
        }

    async def _run(self, hass, check: dict) -> list[tuple[str, str]]:
        from unittest.mock import AsyncMock, MagicMock, patch

        from homeassistant.core import ServiceCall

        from custom_components.adjustable_bed.services import (
            handle_generate_support_bundle,
        )

        events: list[tuple[str, str]] = []

        def _capture(_hass, message, title=None, notification_id=None):
            events.append((str(title), message))

        async def _generate(*args, **kwargs):
            events.append(("__capture_ran__", ""))
            return self._report()

        call = ServiceCall(
            hass,
            DOMAIN,
            "generate_support_bundle",
            {"target_address": "AA:BB:CC:DD:EE:FF", "capture_duration": 5},
        )
        with (
            patch(
                "custom_components.adjustable_bed.support_report.async_check_log_file",
                AsyncMock(return_value=check),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.generate_support_bundle",
                _generate,
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.save_support_bundle",
                MagicMock(return_value="/config/bundle.json"),
            ),
            patch(
                "custom_components.adjustable_bed.services.register_download",
                MagicMock(return_value="/api/download/bundle.json"),
            ),
            patch(
                "homeassistant.components.persistent_notification.async_create",
                _capture,
            ),
        ):
            await handle_generate_support_bundle(call)
        return events

    async def test_warns_before_the_capture_runs(self, hass):
        """The warning must land before the multi-minute capture, not after it."""
        events = await self._run(
            hass,
            {
                "available": False,
                "reason": "missing",
                "path": "/config/home-assistant.log",
                "error": "[Errno 2] No such file or directory",
            },
        )

        titles = [title for title, _ in events]
        assert titles.index("Adjustable bed: this bundle will have no logs") < titles.index(
            "__capture_ran__"
        )
        pre_capture = next(msg for title, msg in events if "no logs" in title)
        assert "will contain no logs" in pre_capture
        assert "Enable debug logging" in pre_capture
        # `logger:` only sets levels; it cannot create a missing log file.
        assert "logger:" not in pre_capture
        # The capture is not aborted: a Bluetooth-only bundle still has value.
        assert "__capture_ran__" in titles

    async def test_unreadable_log_reports_the_error_not_logging_advice(self, hass):
        """A permission problem needs a different remedy than a missing file."""
        events = await self._run(
            hass,
            {
                "available": False,
                "reason": "unreadable",
                "path": "/config/home-assistant.log",
                "error": "[Errno 13] Permission denied",
            },
        )

        pre_capture = next(msg for title, msg in events if "no logs" in title)
        assert "[Errno 13] Permission denied" in pre_capture
        assert "permissions" in pre_capture
        assert "Enable debug logging" not in pre_capture

    async def test_no_warning_when_logs_are_available(self, hass):
        """A healthy install must not be nagged."""
        events = await self._run(
            hass,
            {
                "available": True,
                "reason": None,
                "path": "/config/home-assistant.log",
                "error": None,
            },
        )

        assert not [t for t, _ in events if "will have no logs" in t]


class TestSupportBundleLogProbeSafety:
    """The pre-capture probe must never block or leave a stale warning."""

    def test_probe_refuses_a_fifo_without_opening_it(self, tmp_path):
        """A FIFO would block open() forever, hanging the executor thread."""
        import os

        from custom_components.adjustable_bed.support_report import _probe_log_file

        fifo = tmp_path / "home-assistant.log"
        os.mkfifo(fifo)
        # No writer exists, so a probe that opens this would never return.
        available, reason, error = _probe_log_file(str(fifo))

        assert available is False
        assert reason == "not_a_file"
        assert "not a regular file" in error

    def test_probe_rejects_an_empty_log_file(self, tmp_path):
        """A left-over empty file is readable but will never yield evidence."""
        from custom_components.adjustable_bed.support_report import _probe_log_file

        path = tmp_path / "home-assistant.log"
        path.touch()
        available, reason, error = _probe_log_file(str(path))

        assert available is False
        assert reason == "empty_file"
        assert "is empty" in error

    def test_probe_accepts_a_regular_file(self, tmp_path):
        """A healthy install still reports available."""
        from custom_components.adjustable_bed.support_report import _probe_log_file

        path = tmp_path / "home-assistant.log"
        path.write_text("2026-07-26 00:00:00.000 INFO (MainThread) [x] hi\n")

        assert _probe_log_file(str(path)) == (True, None, None)

    async def test_available_logs_dismiss_a_stale_warning(self, hass):
        """A recovered install must not keep showing the old warning."""
        from unittest.mock import AsyncMock, MagicMock, patch

        from homeassistant.core import ServiceCall

        from custom_components.adjustable_bed.services import (
            handle_generate_support_bundle,
        )

        dismissed: list[str] = []
        report = {
            "notifications": [],
            "evidence": {"log_capture_status": "available", "warnings": []},
        }
        call = ServiceCall(
            hass,
            DOMAIN,
            "generate_support_bundle",
            {"target_address": "AA:BB:CC:DD:EE:FF", "capture_duration": 5},
        )
        with (
            patch(
                "custom_components.adjustable_bed.support_report.async_check_log_file",
                AsyncMock(
                    return_value={
                        "available": True,
                        "reason": None,
                        "path": "/config/home-assistant.log",
                        "error": None,
                    }
                ),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.generate_support_bundle",
                AsyncMock(return_value=report),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.save_support_bundle",
                MagicMock(return_value="/config/bundle.json"),
            ),
            patch(
                "custom_components.adjustable_bed.services.register_download",
                MagicMock(return_value="/api/download/bundle.json"),
            ),
            patch(
                "homeassistant.components.persistent_notification.async_create",
                lambda *a, **k: None,
            ),
            patch(
                "homeassistant.components.persistent_notification.async_dismiss",
                lambda _hass, nid: dismissed.append(nid),
            ),
        ):
            await handle_generate_support_bundle(call)

        assert "adjustable_bed_support_bundle_logs_aa_bb_cc_dd_ee_ff" in dismissed

    async def test_failed_capture_dismisses_the_warning(self, hass):
        """No bundle means the "capture is running anyway" notice must go."""
        from unittest.mock import AsyncMock, MagicMock, patch

        import pytest as _pytest
        from homeassistant.core import ServiceCall

        from custom_components.adjustable_bed.services import (
            handle_generate_support_bundle,
        )

        dismissed: list[str] = []
        call = ServiceCall(
            hass,
            DOMAIN,
            "generate_support_bundle",
            {"target_address": "AA:BB:CC:DD:EE:FF", "capture_duration": 5},
        )
        with (
            patch(
                "custom_components.adjustable_bed.support_report.async_check_log_file",
                AsyncMock(
                    return_value={
                        "available": False,
                        "reason": "missing",
                        "path": "/config/home-assistant.log",
                        "error": "[Errno 2] No such file or directory",
                    }
                ),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.generate_support_bundle",
                AsyncMock(side_effect=RuntimeError("boom")),
            ),
            patch(
                "custom_components.adjustable_bed.services.register_download",
                MagicMock(return_value="/api/download/bundle.json"),
            ),
            patch(
                "homeassistant.components.persistent_notification.async_create",
                lambda *a, **k: None,
            ),
            patch(
                "homeassistant.components.persistent_notification.async_dismiss",
                lambda _hass, nid: dismissed.append(nid),
            ),
            _pytest.raises(RuntimeError),
        ):
            await handle_generate_support_bundle(call)

        assert "adjustable_bed_support_bundle_logs_aa_bb_cc_dd_ee_ff" in dismissed

    async def test_a_slow_probe_does_not_block_the_capture(self, hass):
        """A stalled mount must not hang the service before it even starts."""
        import asyncio as _asyncio
        from unittest.mock import MagicMock, patch

        from homeassistant.core import ServiceCall

        from custom_components.adjustable_bed.services import (
            handle_generate_support_bundle,
        )

        captured = False

        async def _never_returns(_hass):
            await _asyncio.sleep(3600)

        async def _generate(*args, **kwargs):
            nonlocal captured
            captured = True
            return {"notifications": [], "evidence": {"warnings": []}}

        call = ServiceCall(
            hass,
            DOMAIN,
            "generate_support_bundle",
            {"target_address": "AA:BB:CC:DD:EE:FF", "capture_duration": 5},
        )
        with (
            patch("custom_components.adjustable_bed.services._LOG_PROBE_TIMEOUT", 0.01),
            patch(
                "custom_components.adjustable_bed.support_report.async_check_log_file",
                _never_returns,
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.generate_support_bundle",
                _generate,
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.save_support_bundle",
                MagicMock(return_value="/config/bundle.json"),
            ),
            patch(
                "custom_components.adjustable_bed.services.register_download",
                MagicMock(return_value="/api/download/bundle.json"),
            ),
            patch(
                "homeassistant.components.persistent_notification.async_create",
                lambda *a, **k: None,
            ),
            patch(
                "homeassistant.components.persistent_notification.async_dismiss",
                lambda *a, **k: None,
            ),
        ):
            await handle_generate_support_bundle(call)

        assert captured is True

    async def test_completed_logless_bundle_retracts_the_pre_capture_notice(self, hass):
        """The Ready notification repeats the guidance, so the old one must go."""
        from unittest.mock import AsyncMock, MagicMock, patch

        from homeassistant.core import ServiceCall

        from custom_components.adjustable_bed.services import (
            handle_generate_support_bundle,
        )

        dismissed: list[str] = []
        report = {
            "notifications": [],
            "evidence": {
                "log_capture_status": "unavailable",
                "log_capture_reason": "missing",
                "log_capture_error": "[Errno 2] No such file or directory",
                "warnings": [],
            },
        }
        call = ServiceCall(
            hass,
            DOMAIN,
            "generate_support_bundle",
            {"target_address": "AA:BB:CC:DD:EE:FF", "capture_duration": 5},
        )
        with (
            patch(
                "custom_components.adjustable_bed.support_report.async_check_log_file",
                AsyncMock(
                    return_value={
                        "available": False,
                        "reason": "missing",
                        "path": "/config/home-assistant.log",
                        "error": "[Errno 2] No such file or directory",
                    }
                ),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.generate_support_bundle",
                AsyncMock(return_value=report),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.save_support_bundle",
                MagicMock(return_value="/config/bundle.json"),
            ),
            patch(
                "custom_components.adjustable_bed.services.register_download",
                MagicMock(return_value="/api/download/bundle.json"),
            ),
            patch(
                "homeassistant.components.persistent_notification.async_create",
                lambda *a, **k: None,
            ),
            patch(
                "homeassistant.components.persistent_notification.async_dismiss",
                lambda _hass, nid: dismissed.append(nid),
            ),
        ):
            await handle_generate_support_bundle(call)

        assert "adjustable_bed_support_bundle_logs_aa_bb_cc_dd_ee_ff" in dismissed

    async def test_cancelled_capture_retracts_the_notice(self, hass):
        """CancelledError is a BaseException, so except Exception cannot catch it."""
        import asyncio as _asyncio
        from unittest.mock import AsyncMock, MagicMock, patch

        import pytest as _pytest
        from homeassistant.core import ServiceCall

        from custom_components.adjustable_bed.services import (
            handle_generate_support_bundle,
        )

        dismissed: list[str] = []
        call = ServiceCall(
            hass,
            DOMAIN,
            "generate_support_bundle",
            {"target_address": "AA:BB:CC:DD:EE:FF", "capture_duration": 5},
        )
        with (
            patch(
                "custom_components.adjustable_bed.support_report.async_check_log_file",
                AsyncMock(
                    return_value={
                        "available": False,
                        "reason": "missing",
                        "path": "/config/home-assistant.log",
                        "error": "[Errno 2] No such file or directory",
                    }
                ),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.generate_support_bundle",
                AsyncMock(side_effect=_asyncio.CancelledError()),
            ),
            patch(
                "custom_components.adjustable_bed.services.register_download",
                MagicMock(return_value="/api/download/bundle.json"),
            ),
            patch(
                "homeassistant.components.persistent_notification.async_create",
                lambda *a, **k: None,
            ),
            patch(
                "homeassistant.components.persistent_notification.async_dismiss",
                lambda _hass, nid: dismissed.append(nid),
            ),
            _pytest.raises(_asyncio.CancelledError),
        ):
            await handle_generate_support_bundle(call)

        assert "adjustable_bed_support_bundle_logs_aa_bb_cc_dd_ee_ff" in dismissed

    async def test_a_call_without_logs_requested_leaves_the_notice_alone(self, hass):
        """An include_logs: false call must not clear another capture's warning."""
        from unittest.mock import AsyncMock, MagicMock, patch

        from homeassistant.core import ServiceCall

        from custom_components.adjustable_bed.services import (
            handle_generate_support_bundle,
        )

        dismissed: list[str] = []
        report = {"notifications": [], "evidence": {"warnings": []}}
        call = ServiceCall(
            hass,
            DOMAIN,
            "generate_support_bundle",
            {
                "target_address": "AA:BB:CC:DD:EE:FF",
                "capture_duration": 5,
                "include_logs": False,
            },
        )
        with (
            patch(
                "custom_components.adjustable_bed.support_bundle.generate_support_bundle",
                AsyncMock(return_value=report),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.save_support_bundle",
                MagicMock(return_value="/config/bundle.json"),
            ),
            patch(
                "custom_components.adjustable_bed.services.register_download",
                MagicMock(return_value="/api/download/bundle.json"),
            ),
            patch(
                "homeassistant.components.persistent_notification.async_create",
                lambda *a, **k: None,
            ),
            patch(
                "homeassistant.components.persistent_notification.async_dismiss",
                lambda _hass, nid: dismissed.append(nid),
            ),
        ):
            await handle_generate_support_bundle(call)

        # It never raised a notice, so it owns nothing to retract.
        assert dismissed == []

    async def test_empty_log_guidance_survives_to_the_ready_notice(self, hass):
        """An empty file reports "empty", which must not drop the explanation."""
        from unittest.mock import AsyncMock, MagicMock, patch

        from homeassistant.core import ServiceCall

        from custom_components.adjustable_bed.services import (
            handle_generate_support_bundle,
        )

        messages: list[str] = []
        report = {
            "notifications": [],
            "evidence": {"log_capture_status": "empty", "warnings": []},
        }
        call = ServiceCall(
            hass,
            DOMAIN,
            "generate_support_bundle",
            {"target_address": "AA:BB:CC:DD:EE:FF", "capture_duration": 5},
        )
        with (
            patch(
                "custom_components.adjustable_bed.support_report.async_check_log_file",
                AsyncMock(
                    return_value={
                        "available": False,
                        "reason": "empty_file",
                        "path": "/config/home-assistant.log",
                        "error": "/config/home-assistant.log is empty",
                    }
                ),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.generate_support_bundle",
                AsyncMock(return_value=report),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.save_support_bundle",
                MagicMock(return_value="/config/bundle.json"),
            ),
            patch(
                "custom_components.adjustable_bed.services.register_download",
                MagicMock(return_value="/api/download/bundle.json"),
            ),
            patch(
                "homeassistant.components.persistent_notification.async_create",
                lambda _h, message, **k: messages.append(message),
            ),
            patch(
                "homeassistant.components.persistent_notification.async_dismiss",
                lambda *a, **k: None,
            ),
        ):
            await handle_generate_support_bundle(call)

        ready = messages[-1]
        assert "contains no logs" in ready
        assert "Enable debug logging" in ready

    async def test_logs_appearing_during_capture_are_not_called_missing(self, hass):
        """The capture is the authority once it has actually read the file."""
        from unittest.mock import AsyncMock, MagicMock, patch

        from homeassistant.core import ServiceCall

        from custom_components.adjustable_bed.services import (
            handle_generate_support_bundle,
        )

        messages: list[str] = []
        report = {
            "notifications": [],
            "evidence": {"log_capture_status": "available", "warnings": []},
        }
        call = ServiceCall(
            hass,
            DOMAIN,
            "generate_support_bundle",
            {"target_address": "AA:BB:CC:DD:EE:FF", "capture_duration": 5},
        )
        with (
            patch(
                "custom_components.adjustable_bed.support_report.async_check_log_file",
                AsyncMock(
                    return_value={
                        "available": False,
                        "reason": "missing",
                        "path": "/config/home-assistant.log",
                        "error": "gone",
                    }
                ),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.generate_support_bundle",
                AsyncMock(return_value=report),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.save_support_bundle",
                MagicMock(return_value="/config/bundle.json"),
            ),
            patch(
                "custom_components.adjustable_bed.services.register_download",
                MagicMock(return_value="/api/download/bundle.json"),
            ),
            patch(
                "homeassistant.components.persistent_notification.async_create",
                lambda _h, message, **k: messages.append(message),
            ),
            patch(
                "homeassistant.components.persistent_notification.async_dismiss",
                lambda *a, **k: None,
            ),
        ):
            await handle_generate_support_bundle(call)

        # The log turned up during the window, so the Ready notice must not
        # claim the bundle has none.
        assert "contains no logs" not in messages[-1]

    async def test_notice_survives_until_the_last_overlapping_capture(self, hass):
        """A short capture finishing first must not strand a longer one."""
        from unittest.mock import AsyncMock, MagicMock, patch

        from homeassistant.core import ServiceCall

        from custom_components.adjustable_bed.services import (
            _LOG_NOTICE_OWNERS,
            handle_generate_support_bundle,
        )

        notice_id = "adjustable_bed_support_bundle_logs_aa_bb_cc_dd_ee_ff"
        dismissed: list[str] = []
        # A longer logless capture is already running and owns the notice.
        other = object()
        hass.data.setdefault(_LOG_NOTICE_OWNERS, {})[notice_id] = {other}

        report = {
            "notifications": [],
            "evidence": {
                "log_capture_status": "unavailable",
                "log_capture_reason": "missing",
                "log_capture_error": "gone",
                "warnings": [],
            },
        }
        call = ServiceCall(
            hass,
            DOMAIN,
            "generate_support_bundle",
            {"target_address": "AA:BB:CC:DD:EE:FF", "capture_duration": 5},
        )
        with (
            patch(
                "custom_components.adjustable_bed.support_report.async_check_log_file",
                AsyncMock(
                    return_value={
                        "available": False,
                        "reason": "missing",
                        "path": "/config/home-assistant.log",
                        "error": "gone",
                    }
                ),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.generate_support_bundle",
                AsyncMock(return_value=report),
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.save_support_bundle",
                MagicMock(return_value="/config/bundle.json"),
            ),
            patch(
                "custom_components.adjustable_bed.services.register_download",
                MagicMock(return_value="/api/download/bundle.json"),
            ),
            patch(
                "homeassistant.components.persistent_notification.async_create",
                lambda *a, **k: None,
            ),
            patch(
                "homeassistant.components.persistent_notification.async_dismiss",
                lambda _hass, nid: dismissed.append(nid),
            ),
        ):
            await handle_generate_support_bundle(call)

        # The longer capture still owns it, so nothing was retracted.
        assert dismissed == []
        assert other in hass.data[_LOG_NOTICE_OWNERS][notice_id]

    async def test_timed_out_probe_still_lets_the_capture_read_logs(self, hass):
        """A timeout is inconclusive, so it must not disable logs for the capture.

        Home Assistant's shared executor can be saturated enough that the probe
        job never starts. Treating that as a wedged path would drop logs from a
        minutes-long capture over a few seconds of queue delay.
        """
        import asyncio as _asyncio
        from unittest.mock import MagicMock, patch

        from homeassistant.core import ServiceCall

        from custom_components.adjustable_bed.services import (
            handle_generate_support_bundle,
        )

        seen: dict = {}
        titles: list[str] = []

        async def _never_returns(_hass):
            await _asyncio.sleep(3600)

        async def _generate(*args, **kwargs):
            seen.update(kwargs)
            return {
                "notifications": [],
                "evidence": {"log_capture_status": "available", "warnings": []},
            }

        call = ServiceCall(
            hass,
            DOMAIN,
            "generate_support_bundle",
            {"target_address": "AA:BB:CC:DD:EE:FF", "capture_duration": 5},
        )
        with (
            patch("custom_components.adjustable_bed.services._LOG_PROBE_TIMEOUT", 0.01),
            patch(
                "custom_components.adjustable_bed.support_report.async_check_log_file",
                _never_returns,
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.generate_support_bundle",
                _generate,
            ),
            patch(
                "custom_components.adjustable_bed.support_bundle.save_support_bundle",
                MagicMock(return_value="/config/bundle.json"),
            ),
            patch(
                "custom_components.adjustable_bed.services.register_download",
                MagicMock(return_value="/api/download/bundle.json"),
            ),
            patch(
                "homeassistant.components.persistent_notification.async_create",
                lambda _h, message, title=None, **k: titles.append(str(title)),
            ),
            patch(
                "homeassistant.components.persistent_notification.async_dismiss",
                lambda *a, **k: None,
            ),
        ):
            await handle_generate_support_bundle(call)

        assert seen["include_logs"] is True
        # Nothing was concluded, so the user is not warned about missing logs.
        assert not [t for t in titles if "no logs" in t]

    async def test_a_symlinked_log_file_is_accepted(self, tmp_path):
        """A symlink to a real log is a legitimate setup and must be followed."""
        from custom_components.adjustable_bed.support_report import _probe_log_file

        real = tmp_path / "real.log"
        real.write_text("2026-07-26 00:00:00.000 INFO (MainThread) [x] hi\n")
        link = tmp_path / "home-assistant.log"
        link.symlink_to(real)

        assert _probe_log_file(str(link)) == (True, None, None)


def _profile_bundle_report(address: str) -> DiagnosticReport:
    """Return the smallest capture result a configured bundle accepts."""
    return DiagnosticReport(
        metadata={"version": "2.0"},
        device={"address": address},
        advertisement=None,
        advertisements_by_source=[],
        detection={},
        gatt_services=[],
        gatt_summary={},
        device_information={},
        notifications=[],
        notification_summary={},
        adapter_details={},
        connection_history={},
        connection_attempt_details=[],
        command_trace=[],
        errors=[],
    )


async def _bundle_for(hass: HomeAssistant, entry: MockConfigEntry, address: str) -> dict:
    with (
        patch.object(
            BLEDiagnosticRunner,
            "run_diagnostics",
            new=AsyncMock(return_value=_profile_bundle_report(address)),
        ),
        patch(
            "custom_components.adjustable_bed.support_bundle.bluetooth.async_current_scanners",
            return_value=[],
        ),
    ):
        return await generate_support_bundle(
            hass, address=address, capture_duration=0, include_logs=False, entry=entry
        )


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_bundle_shows_the_schema_5_migration_record(
    hass: HomeAssistant, mock_config_entry_data: dict
) -> None:
    """A migrated entry's bundle keeps the old schema, its saved fields and the new id."""
    data = {
        **mock_config_entry_data,
        CONF_BED_TYPE: BED_TYPE_KEESON,
        CONF_PROTOCOL_VARIANT: "sino",
    }
    entry = MockConfigEntry(domain=DOMAIN, data=data, version=4, minor_version=3)
    entry.add_to_hass(hass)
    await async_migrate_entry(hass, entry)

    report = await _bundle_for(hass, entry, data[CONF_ADDRESS])

    assert report["profile"] == {
        "schema_version": 5,
        "schema_minor_version": entry.minor_version,
        "profile_id": "keeson:sino",
        "migration": {
            "from_version": 4,
            "from_minor_version": 3,
            "resolver_version": PROFILE_RESOLVER_VERSION,
            "profile_id": "keeson:sino",
            "fields": {CONF_BED_TYPE: BED_TYPE_KEESON, CONF_PROTOCOL_VARIANT: "sino"},
            # Schema 5.6 saved the connection 4.x ran with and dropped an
            # angle-sensing value equal to the route's default.
            "settings_5_6": {"data": ["connection_mode=idle", "disable_angle_sensing"]},
        },
    }


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_paired_bundle_shows_each_side_and_the_one_it_targets(hass: HomeAssistant) -> None:
    left = {CONF_SIDE: "left", CONF_ADDRESS: "AA:BB:CC:DD:EE:0A", CONF_BED_TYPE: BED_TYPE_LINAK}
    right = {
        CONF_SIDE: "right",
        CONF_ADDRESS: "AA:BB:CC:DD:EE:0B",
        CONF_BED_TYPE: BED_TYPE_KEESON,
        CONF_PROTOCOL_VARIANT: "sino",
    }
    data = {
        CONF_PAIR_ID: "pair_1",
        CONF_PAIR_MODE: PAIR_MODE_SEPARATE_ADDRESS,
        CONF_BED_TYPE: BED_TYPE_LINAK,
        CONF_PAIR_CHILDREN: [left, right],
    }
    entry = MockConfigEntry(domain=DOMAIN, data=data, version=4, minor_version=3)
    entry.add_to_hass(hass)
    await async_migrate_entry(hass, entry)

    profile = (await _bundle_for(hass, entry, "aa:bb:cc:dd:ee:0b"))["profile"]

    assert profile["sides"] == {
        "left": {"profile_id": "linak", "targeted": False},
        "right": {"profile_id": "keeson:sino", "targeted": True},
    }
    assert profile["migration"]["from_version"] == 4
    assert profile["migration"]["sides"]["right"] == {
        "profile_id": "keeson:sino",
        "fields": {CONF_BED_TYPE: BED_TYPE_KEESON, CONF_PROTOCOL_VARIANT: "sino"},
    }
