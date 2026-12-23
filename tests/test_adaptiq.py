"""Adaptiq Sleep setup, profile edits and live BLE ownership."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.adaptiq.comfort import Comfort
from custom_components.adjustable_bed.beds.adaptiq.controller import AdaptiqController
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.bluetooth_transport import ConnectionPath, TransportClass
from custom_components.adjustable_bed.codec import adaptiq as wire
from custom_components.adjustable_bed.const import DOMAIN, requires_pairing
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import adaptiq as app
from custom_components.adjustable_bed.redaction import REDACTED, redact_bundle
from custom_components.adjustable_bed.runtime_data import entry_runtime
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices
from tests.form_helpers import select_options

ADDRESS = "AA:BB:CC:DD:EE:FF"


def test_only_the_advertised_service_matches(mock_bluetooth_service_info):
    info = mock_bluetooth_service_info
    info.name = "Unrelated"
    info.device.name = info.advertisement.local_name = info.name
    info.service_uuids = [app.ADVERTISED_SERVICE.upper()]
    result = detect_bed_type_detailed(info)
    assert (result.bed_type, result.confidence) == ("adaptiq", 1.0)
    assert requires_pairing("adaptiq")
    info.name = info.device.name = info.advertisement.local_name = "Adaptiq Sleep"
    info.service_uuids = [wire.characteristic(0, 0)]
    assert detect_bed_type_detailed(info).bed_type != "adaptiq"


@pytest.fixture
async def mattress(
    hass,
    mock_coordinator_connected,
    mock_establish_connection,
    mock_bleak_client,
    enable_custom_integrations,
    monkeypatch,
):
    client = mock_bleak_client
    client.pair = AsyncMock(return_value=True)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.client_source",
        lambda _: "proxy-one",
    )
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.async_path_for_source",
        lambda *_, **_kwargs: ConnectionPath("proxy-one", TransportClass.PROXY),
    )
    client.services = FakeServices(case("adaptiq")[1])
    client.write_gatt_char = AsyncMock()
    client.read_gatt_char = AsyncMock(return_value=bytearray())
    client.start_notify = AsyncMock()
    client.stop_notify = AsyncMock()
    monkeypatch.setattr(AdaptiqController, "profile", replace(app.ADAPTIQ, interval_ms=0))
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Mattress",
        unique_id=ADDRESS,
        data={
            "address": ADDRESS,
            "name": "Mattress",
            "bed_type": "adaptiq",
            "connection_mode": "idle",
            "preferred_adapter": "auto",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coord = entry_runtime(hass, entry.entry_id)
    assert await coord.async_connect()
    assert isinstance(coord.controller, AdaptiqController)
    assert not mock_establish_connection.await_args.kwargs["pair"]
    client.pair.assert_awaited_once()
    assert entry.data["ble_bond_attempted_source"] == "proxy-one"
    assert "ble_bond_context" not in entry.data
    registry = er.async_get(hass)
    rows = er.async_entries_for_config_entry(registry, entry.entry_id)
    assert not any(row.domain == "cover" for row in rows)
    assert not client.write_gatt_char.called
    return coord.controller, client, {r.unique_id.removeprefix(ADDRESS + "_"): r for r in rows}


def _writes(client):
    assert all(c.kwargs["response"] for c in client.write_gatt_char.await_args_list)
    return [(c.args[0].uuid, c.args[1].hex()) for c in client.write_gatt_char.await_args_list]


@pytest.fixture
def profile(hass, mattress):
    _, client, rows = mattress
    device = next(row.device_id for row in rows.values() if row.device_id)

    async def send(operation, **kwargs):
        client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            DOMAIN,
            "adaptiq_profile",
            {"device_id": device, "operation": operation, "confirmed": True, **kwargs},
            blocking=True,
        )
        return _writes(client)

    return send


async def test_profile_workflows_use_real_action(profile, mattress):
    """22 workflows. Code sharing, validation and cancel are local and send nothing."""
    controller, client, _ = mattress
    cases = json.loads((Path(__file__).parent / "fixtures/adaptiq/profiles.json").read_text())
    for body, kg, (posture, general, deltas), events in cases:
        await profile(
            "apply",
            body="a_type" if body == "ATYPE" else body.lower(),
            weight_kg=kg,
            posture=posture.lower(),
            general=general,
            adjustments=deltas,
        )
        for (action, *args), expected, frames in events:
            match action:
                case "onboarding.slider":
                    sent = await profile("onboarding_edit", zone=args[0], level=args[1])
                case "main.reset":
                    sent = await profile("reset_zones")
                case "profile.reset" | "store.reset" | "onboarding.reset":
                    sent = await profile("reset")
                case "main.general":
                    sent = await profile("apply", general=args[0])
                case "profile.preview":
                    saved = controller.persisted_app_state
                    if not frames:
                        with pytest.raises(ServiceValidationError):
                            await profile("preview_code", comfort_code=args[0])
                        assert not _writes(client)
                        continue
                    sent = await profile("preview_code", comfort_code=args[0])
                    assert controller.persisted_app_state == saved
                case "profile.save" | "onboarding.import" | "store.confirm":
                    sent = await profile("import_code", comfort_code=args[0])
                case "select.generated":
                    sent = await profile("select_posture", posture=args[0].lower())
                case "profile.cancel" | "profile.share" | "store.type" | "store.validate":
                    continue
                case _:
                    pytest.fail(action)
            assert sent == list(zip(wire.TARGET, frames, strict=True))
            if action != "profile.preview":
                selected = Comfort.restore(controller.persisted_app_state).selected
                assert [
                    selected.posture.upper(),
                    selected.general,
                    list(selected.adjustments),
                ] == expected
    assert "weight_kg" not in json.dumps(controller.persisted_app_state)


@pytest.mark.parametrize(
    ("body", "kg", "posture", "zone", "general"),
    [("a_type", 100, "belly", 3, 0), ("v_type", 50, "side", 2, 2)],
)
async def test_absolute_edits_outside_the_baseline_range(
    profile, mattress, body, kg, posture, zone, general
):
    ctrl, _, _ = mattress
    await profile("apply", body=body, weight_kg=kg, posture=posture, general=general)
    selected = Comfort.restore(ctrl.persisted_app_state).selected
    assert not 0 <= selected.baseline[zone - 1] <= 10
    sent = await profile("edit_zone", zone=zone, level=0.5)
    assert sent[zone - 1] == (wire.TARGET[zone - 1], "0000003f")
    assert await profile("store_edit", zone=zone, level=0.3) == [
        (wire.TARGET[zone - 1], "9a99993e")
    ]
    assert Comfort.restore(ctrl.persisted_app_state).selected.levels[zone - 1] == 0.3


@pytest.mark.parametrize(
    ("operation", "kwargs"),
    [
        ("remove", {}),
        ("unassign", {}),
        ("select_profile", {"body": "oval", "weight_kg": 80}),
        ("onboarding_remove", {"adjustments": [-10] * 5}),
    ],
)
async def test_failed_detection_shutdown_preserves_presets(profile, mattress, operation, kwargs):
    ctrl, client, _ = mattress
    await profile("assign", body="square", weight_kg=80)
    await profile("generate")
    await profile("select_profile", enabled=True)
    saved = ctrl.persisted_app_state

    async def fail_shutdown(char, _data, **_kwargs):
        if char.uuid == wire.DETECTION:
            raise BedNotConnectedError

    client.write_gatt_char.reset_mock()
    client.write_gatt_char.side_effect = fail_shutdown
    with pytest.raises(BedNotConnectedError):
        await ctrl.profile_action(operation, **kwargs)
    assert _writes(client) == [(wire.DETECTION, "00")]
    assert ctrl.persisted_app_state == saved


@pytest.mark.parametrize(
    ("operation", "failed_at", "error", "reapply"),
    [
        ("remove", "back", BedNotConnectedError, False),
        ("remove", "side", asyncio.CancelledError, True),
        ("onboarding_remove", "side", BedNotConnectedError, True),
    ],
)
async def test_interrupted_clear_requires_reassigning_the_slot(
    profile, mattress, operation, failed_at, error, reapply
):
    ctrl, client, _ = mattress
    await profile("assign", body="square", weight_kg=80, posture="side")
    slots = await profile("generate")
    await profile("select_profile", enabled=True, reapply=reapply)

    async def interrupt(char, _data, **_kwargs):
        if char.uuid == wire.SLOTS[failed_at]:
            raise error

    client.write_gatt_char.reset_mock()
    client.write_gatt_char.side_effect = interrupt
    with pytest.raises(error):
        await ctrl.profile_action(operation, posture="side", adjustments=[-10] * 5)
    assert _writes(client)[:2] == [(wire.DETECTION, "00"), (wire.SLOTS["side"], "00" * 20)]
    client.write_gatt_char.side_effect = None
    client.write_gatt_char.reset_mock()
    ctrl.restore_persisted_app_state(json.loads(json.dumps(ctrl.persisted_app_state)))
    await ctrl.async_after_connect(None)
    with pytest.raises(ServiceValidationError, match="Assign a firmness preset"):
        await ctrl.controller_switch_specs[0].set_fn(ctrl, True)
    assert not _writes(client)
    with pytest.raises(ServiceValidationError):
        await profile("onboarding_toggle", enabled=True, confirmed=False)
    assert not _writes(client)
    assert await profile("onboarding_toggle", enabled=True) == [slots[0], (wire.DETECTION, "01")]


async def test_interrupted_save_preserves_assigned_zero_levels(profile, mattress):
    ctrl, client, _ = mattress
    await profile("assign", body="square", weight_kg=80, posture="back")
    await profile("generate")
    await profile("select_profile", enabled=True, reapply=True)
    await profile("save_main", adjustments=[-10] * 5)
    saved = ctrl.persisted_app_state

    async def interrupt(char, _data, **_kwargs):
        if char.uuid in wire.TARGET:
            raise BedNotConnectedError

    client.write_gatt_char.reset_mock()
    client.write_gatt_char.side_effect = interrupt
    with pytest.raises(BedNotConnectedError):
        await ctrl.profile_action("save_main")
    assert _writes(client)[:1] == [(wire.SLOTS["back"], "00" * 20)]
    assert ctrl.persisted_app_state == saved


async def test_incomplete_restore_stops_on_conflicting_detection_feedback(profile, mattress):
    ctrl, client, _ = mattress
    sent = await profile("select_profile", body="oval", weight_kg=80, reapply=True)
    assert sent[:2] == [(wire.DETECTION, "00"), (wire.SLOTS["side"], "00" * 20)]
    char, handler = next(
        c.args for c in client.start_notify.await_args_list if c.args[0].uuid == wire.DETECTION
    )

    async def still_enabled(*_args, **_kwargs):
        handler(char, bytearray(b"\x01"))

    client.write_gatt_char.reset_mock()
    client.write_gatt_char.side_effect = still_enabled
    with pytest.raises(ServiceValidationError, match="Turn off automatic"):
        await ctrl.async_after_connect(None)
    assert _writes(client) == [(wire.DETECTION, "00")]


async def test_assignment_and_confirmation(profile, mattress):
    ctrl, client, _ = mattress
    with pytest.raises(ServiceValidationError):
        await profile("assign", body="square", weight_kg=80, confirmed=False)
    assert not _writes(client)
    sent = await profile("assign", body="square", weight_kg=80)
    assert sent[0] == (wire.DETECTION, "00")
    assert [u for u, _ in sent[1:]] == list(wire.SLOTS.values())
    assert sent[1][1] == sent[3][1] == "00" * 20
    with pytest.raises(ServiceValidationError):
        await ctrl.controller_switch_specs[0].set_fn(ctrl, True)
    sent = await profile("generate")
    assert all(payload != "00" * 20 for _, payload in sent)
    sent = await profile("select_profile", enabled=True, reapply=True)
    assert sent[3] == (wire.DETECTION, "01")
    with pytest.raises(ServiceValidationError, match="Turn off automatic"):
        await profile("apply", body="oval", weight_kg=50)
    assert not _writes(client)
    client.write_gatt_char.reset_mock()
    ctrl.restore_persisted_app_state(json.loads(json.dumps(ctrl.persisted_app_state)))
    await ctrl.async_after_connect(None)
    assert _writes(client) == sent[:3] + sent[4:]
    assert len(await profile("save_main", assigned=False)) == 5
    assert (await profile("save_main", assigned=True))[0] == sent[1]
    assert await profile("onboarding_remove") == [sent[1], (wire.DETECTION, "00")]
    assert (await profile("save_main"))[:2] == [
        (wire.DETECTION, "00"),
        (wire.SLOTS["back"], "00" * 20),
    ]
    assert await profile("onboarding_assign") == [sent[1]]
    assert (await profile("unassign"))[0] == (wire.DETECTION, "00")
    assert await profile("onboarding_toggle", enabled=True) == [sent[1], (wire.DETECTION, "01")]
    assert len(await profile("save_position")) == 8
    assert len(await profile("save_profile")) == 3
    assert (await profile("remove"))[0] == (wire.DETECTION, "00")
    assert await profile("onboarding_toggle", enabled=True) == [(wire.DETECTION, "00")]
    assert await profile("store_edit", zone=2, level=0.4) == [(wire.TARGET[1], "cdcccc3e")]
    assert (await profile("edit_zone", zone=1, level=0.9))[0] == (wire.TARGET[0], "6666663f")


async def test_import_does_not_replace_an_assigned_preset(profile):
    assigned = await profile("assign", body="square", weight_kg=80)
    targets = await profile("import_code", comfort_code="0234560")
    selection = await profile("select_profile")
    assert selection == assigned + targets
    assert await profile("generate") == assigned
    assert await profile("save_profile") == assigned
    assert await profile("save_position") == assigned + targets
    assert await profile("save_main") == targets
    assert (await profile("save_main", assigned=False)) == targets
    assert (await profile("save_main", assigned=True))[0] != assigned[2]


async def test_feedback_and_toggle_through_entities(hass, mattress):
    _, client, rows = mattress

    def report(uuid, data):
        char, handler = next(
            c.args for c in client.start_notify.await_args_list if c.args[0].uuid == uuid
        )
        handler(char, bytearray.fromhex(data))

    def entity(suffix):
        return next(row.entity_id for key, row in rows.items() if key.endswith(suffix))

    report(wire.MODE, "01")
    report(wire.DURATION, "c0270900")
    report(wire.PROGRESS, "0000003f")
    report(wire.CURRENT[1], "cdcccc3e")
    report(wire.TARGET[1], "0000003f")
    report(wire.ACTIVE, "01")
    assert hass.states.get(entity("adaptiq_relaxation")).state == "breathing_2"
    assert hass.states.get(entity("adaptiq_remaining")).state == "5"
    assert hass.states.get(entity("adaptiq_current_2")).state == "0.4"
    assert hass.states.get(entity("adaptiq_zone_2")).state == "0.5"
    assert hass.states.get(entity("adaptiq_adjusting")).state == "on"
    for option in ("breathing_2", "breathing_1", "off"):
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": entity("adaptiq_relaxation"), "option": option},
            blocking=True,
        )
    assert _writes(client) == [(wire.PLAY, value) for value in ("00", "02", "00")]


async def test_no_partial_or_redirected_sweep(mattress):
    ctrl, client, _ = mattress
    write = ctrl.controller_button_specs[0].press_fn
    last = client.services.get_characteristic(wire.TARGET[-1])
    last.properties = ["write-without-response"]
    with pytest.raises(BedNotConnectedError):
        await write(ctrl)
    assert not _writes(client)
    last.properties = ["write"]

    async def change_link(*_args, **_kwargs):
        client.services = FakeServices(case("adaptiq")[1])

    client.write_gatt_char.side_effect = change_link
    with pytest.raises(BedNotConnectedError):
        await write(ctrl)
    assert len(_writes(client)) == 1
    client.address = "AA:BB:CC:DD:EE:00"
    with pytest.raises(BedNotConnectedError):
        await ctrl.async_on_connect(None)


async def test_private_values_in_raw_address_capture(hass, mattress):
    ctrl, client, _ = mattress
    runner = BLEDiagnosticRunner(hass, ADDRESS)
    runner._client = client
    client.read_gatt_char.return_value = bytearray(b"Private")
    services = await runner._enumerate_services()
    rows = {row.uuid: row for service in services for row in service.characteristics}
    for uuid in (wire.SERIAL, wire.RESULT, wire.SLOTS["back"], wire.TARGET[1]):
        row = rows[uuid]
        assert row.read_result["hex"] == REDACTED
        await runner._handle_notification(uuid, b"Private")
        assert runner._notifications[-1].data_hex == REDACTED
    assert (await runner._read_device_information())["serial_number"] == REDACTED
    runner._client = None
    await runner._handle_notification(wire.SERIAL, b"Private")
    assert runner._notifications[-1].data_hex == REDACTED
    assert ctrl._format_command_trace_payload(b"Private") is None
    assert redact_bundle({"sleep_status": -1})["sleep_status"] == "<int>"


async def test_raw_first_serial_stays_private_during_disconnect(hass, mattress):
    _, client, _ = mattress
    runner = BLEDiagnosticRunner(hass, ADDRESS)
    runner._client = client
    client.services = FakeServices(
        {
            "services": {"device-info": [wire.SERIAL], "mattress": [wire.TARGET[0]]},
            "properties": {wire.SERIAL: ["read"], wire.TARGET[0]: ["write"]},
        }
    )

    async def disconnect(_char):
        client.services = None
        return bytearray(b"Private")

    client.read_gatt_char.side_effect = disconnect
    services = await runner._enumerate_services()
    assert services[0].characteristics[0].read_result["hex"] == REDACTED
    await runner._handle_notification(wire.SERIAL, b"Private")
    assert runner._notifications[-1].data_hex == REDACTED


async def test_discovery_asks_before_pairing(
    hass, mock_bluetooth_service_info, mock_establish_connection, enable_custom_integrations
):
    info = mock_bluetooth_service_info
    info.name = info.device.name = info.advertisement.local_name = "Mattress"
    info.service_uuids = [app.ADVERTISED_SERVICE]
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
    )
    assert result["step_id"] == "bluetooth_confirm"
    assert "Adaptiq Sleep" in select_options(result, "bed_type")["adaptiq"]
    assert not mock_establish_connection.called
    hass.config_entries.flow.async_abort(result["flow_id"])


async def test_report_during_write_wins_and_old_callbacks_are_ignored(hass, mattress):
    ctrl, client, rows = mattress
    char, handler = next(
        c.args for c in client.start_notify.await_args_list if c.args[0].uuid == wire.TARGET[0]
    )

    async def report(*_args, **_kwargs):
        handler(char, bytearray.fromhex("0000003f"))

    client.write_gatt_char.side_effect = report
    entity = next(row.entity_id for key, row in rows.items() if key.endswith("adaptiq_zone_1"))
    await hass.services.async_call(
        "number", "set_value", {"entity_id": entity, "value": 1}, blocking=True
    )
    assert hass.states.get(entity).state == "0.5"
    ctrl.on_disconnect()
    handler(char, bytearray.fromhex("00000000"))
    assert hass.states.get(entity).state == "0.5"


async def test_existing_bond_uses_only_the_exact_adapter(hass, mock_bleak_client):
    from custom_components.adjustable_bed.bluetooth_bond import BluezReadStatus, LocalBondInventory
    from custom_components.adjustable_bed.bluetooth_freshness import (
        AdvertisementEvidence,
        FreshnessStatus,
    )
    from tests.test_config_flow import (
        _bond_record,
        _finish_pairing,
        _pairing_flow,
        _patch_inventory,
        _patch_local_prediction,
    )

    flow = _pairing_flow(hass)
    flow._manual_data.update(bed_type="adaptiq", address=ADDRESS)
    record = _bond_record()
    inventory = LocalBondInventory(status=BluezReadStatus.OK, records=(record,))
    source = "11:22:33:44:55:66"
    local = ConnectionPath(source, TransportClass.LOCAL, adapter="hci0")
    fresh = AdvertisementEvidence(status=FreshnessStatus.FRESH, age_seconds=0, source=source)
    client = mock_bleak_client
    client.pair = AsyncMock()
    client.read_gatt_char = AsyncMock()
    with (
        _patch_inventory(inventory),
        _patch_local_prediction(),
        patch(
            "custom_components.adjustable_bed.config_flow.async_wait_for_advertisement",
            new=AsyncMock(return_value=(fresh, client)),
        ),
        patch("bleak_retry_connector.establish_connection", new=AsyncMock(return_value=client)),
        patch("custom_components.adjustable_bed.config_flow.client_source", return_value=source),
        patch(
            "custom_components.adjustable_bed.config_flow.async_path_for_source", return_value=local
        ),
        patch(
            "custom_components.adjustable_bed.bond_verification.async_read_local_bonds",
            new=AsyncMock(return_value=inventory),
        ),
    ):
        await flow.async_step_bluetooth_pairing({"action": "use_existing_bond"})
        result = await _finish_pairing(hass, flow)
    assert result["data"]["ble_bond_context"]["source"] == source
    client.pair.assert_not_awaited()
    client.read_gatt_char.assert_not_awaited()


async def test_reported_detection_guards_first_assignment(profile, mattress):
    ctrl, client, _ = mattress
    char, handler = next(
        c.args for c in client.start_notify.await_args_list if c.args[0].uuid == wire.DETECTION
    )
    handler(char, bytearray(b"\x01"))
    with pytest.raises(ServiceValidationError, match="Turn off automatic"):
        await profile("assign", body="square", weight_kg=80)
    assert not _writes(client)
    await ctrl.controller_switch_specs[0].set_fn(ctrl, False)
    sent = await profile("assign", body="square", weight_kg=80)
    assert [key for key, _ in sent] == [wire.DETECTION, *wire.SLOTS.values()]


@pytest.mark.parametrize("report_duration", (False, True))
async def test_progress_during_duration_write(hass, mattress, report_duration):
    ctrl, client, rows = mattress

    def report(uuid, data):
        char, handler = next(
            c.args for c in client.start_notify.await_args_list if c.args[0].uuid == uuid
        )
        handler(char, bytearray.fromhex(data))

    report(wire.DURATION, "c0270900")
    report(wire.PROGRESS, "00000000")

    async def progress(*_args, **_kwargs):
        report(wire.PROGRESS, "0000003f")
        if report_duration:
            report(wire.DURATION, "e0930400")

    client.write_gatt_char.side_effect = progress
    await ctrl.set_massage_timer(15)
    entity = next(row.entity_id for key, row in rows.items() if key.endswith("adaptiq_remaining"))
    assert hass.states.get(entity).state == ("2" if report_duration else "7")


async def test_failed_unrelated_subscription_does_not_block_mattress(mattress):
    from bleak.exc import BleakError

    ctrl, client, _ = mattress
    await ctrl.stop_notify()
    client.services = FakeServices(
        {
            "services": {"mattress": ["unknown", wire.TARGET[0]]},
            "properties": {"unknown": ["notify", "read"], wire.TARGET[0]: ["notify", "write"]},
        }
    )
    client.start_notify.side_effect = [BleakError("unsupported"), None]
    client.read_gatt_char.reset_mock()
    session = AsyncMock()
    session.async_start_notify = ctrl.start_notify
    await ctrl.async_on_connect(session)
    assert client.read_gatt_char.await_args.args[0].uuid == "unknown"
    await ctrl.controller_number_specs[0].set_fn(ctrl, 0.5)
    assert _writes(client) == [(wire.TARGET[0], "0000003f")]
