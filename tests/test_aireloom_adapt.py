"""Real setup, action admission, staged pressure checks and private readings."""

import asyncio

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adjustable_bed.beds.aireloom_adapt.controller import _TESTS
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.codec import aireloom_adapt as wire
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.profiles import aireloom_adapt as app
from custom_components.adjustable_bed.redaction import REDACTED, redact_bundle, redact_data
from tests import aireloom_adapt_vectors as vectors
from tests.aireloom_adapt_support import ADDRESS, attach, writes

pytestmark = pytest.mark.usefixtures("mock_coordinator_connected", "enable_custom_integrations")


def test_masked_service_in_picker(mock_bluetooth_service_info):
    info = mock_bluetooth_service_info
    info.name = "Mattress"
    info.manufacturer_data = {}
    info.service_uuids = [app.PREFIX + "060504030201"]
    record = bytes.fromhex("1107010203040506") + b"ACSEDttaMi"
    for raw in (b"", b"\2\1\6" + record):
        info.raw = raw
        assert detect_bed_type_detailed(info).bed_type == "aireloom_adapt"
    for raw in (record, b"\2\1\6" + record[:-1], b"\2\1\6" + record.replace(b"Mi", b"MI")):
        info.raw = raw
        assert detect_bed_type_detailed(info).bed_type != "aireloom_adapt"
    info.raw = b""
    info.name = "Aireloom"
    info.service_uuids = [wire.MATTRESS]
    assert detect_bed_type_detailed(info).bed_type != "aireloom_adapt"


@pytest.mark.parametrize("key", app.LAYOUTS)
async def test_quality_stages(hass, mock_bleak_client, monkeypatch, key):
    run, receiver, coordinator, _ = await attach(hass, mock_bleak_client, monkeypatch, key)
    # This revision blocks ordinary profile changes, but permits the test.
    receiver.readings[wire.SOFTWARE] = bytes([0x20, 50])
    opts = {"confirmed": True, "empty": True}
    with pytest.raises(ServiceValidationError):
        await run("quality_high", confirmed=True)
    with pytest.raises(ServiceValidationError):
        await run("quality_low", **opts)
    assert not writes(mock_bleak_client)
    high = await run("quality_high", **opts)
    assert high["result"] == "S" and len(high["baseline_mb"]) == (6 if key == "5" else 12)
    assert writes(mock_bleak_client) == [vectors.HIGH_SINGLE if key == "5" else vectors.HIGH]
    assert (await run("quality_wait", **opts)) == {"wait_seconds": 600}
    with pytest.raises(ServiceValidationError):
        await run("quality_compare", **opts)
    assert not writes(mock_bleak_client)
    _TESTS[coordinator].deadline = 0
    receiver.status = bytes([129 if key == "1" else 130]) * 12 + bytes(8)
    result = await run("quality_compare", **opts)
    assert result["result"] == ("X" if key == "1" else "E")
    assert (await run("quality_low", **opts))["result"] == "pass"
    assert writes(mock_bleak_client) == [vectors.LOW_SINGLE if key == "5" else vectors.LOW]
    with pytest.raises(ServiceValidationError):
        await run("quality_low", **opts)


@pytest.fixture
async def mattress(hass, mock_bleak_client, monkeypatch):
    return await attach(hass, mock_bleak_client, monkeypatch)


async def test_low_test_checks_report_then_live_pressure(mattress, mock_bleak_client):
    run, receiver, coordinator, notify = mattress
    opts = {"confirmed": True, "empty": True}
    await run("quality_high", **opts)
    await run("quality_wait", **opts)
    _TESTS[coordinator].deadline = 0
    await run("quality_compare", **opts)

    async def respond(char, data, **kwargs):
        assert char.uuid == wire.PROFILE
        notify(char.uuid, bytes.fromhex("ff010000" + "8a" * 12))
        notify(wire.STATUS, bytes([4, 5, 14, 8, 9, 15]) * 2 + bytes(8))

    mock_bleak_client.write_gatt_char.side_effect = respond
    assert await run("quality_low", **opts) == {"result": "outliers", "retries": 3}
    assert writes(mock_bleak_client) == [vectors.LOW, *([vectors.MASK] * 3)]


async def test_no_unconfirmed_writes_or_wrong_layout(mattress, mock_bleak_client):
    run, receiver, _, notify = mattress
    for operation in ("apply_profile", "stop_session", "correct", "erase", "quality_high"):
        with pytest.raises(ServiceValidationError):
            await run(operation)
        assert not writes(mock_bleak_client)
    for target in (None, "both"):
        with pytest.raises(ServiceValidationError):
            await run(
                "apply_profile",
                **({"mattress_side": target} if target else {}),
                levels="12345612",
                confirmed=True,
            )
        assert not writes(mock_bleak_client)
    receiver.status = bytes(12) + b"\1" + bytes(7)
    with pytest.raises(ServiceValidationError):
        await run("quality_high", empty=True, confirmed=True)
    assert not writes(mock_bleak_client)
    receiver.readings[wire.SOFTWARE] = bytes([0x20, 50])
    with pytest.raises(ServiceValidationError):
        await run("status")
    with pytest.raises(ServiceValidationError):
        await run("apply_profile", mattress_side="left", levels="12345612", confirmed=True)
    assert not writes(mock_bleak_client)
    assert (await run("stop_session", mattress_side="left", confirmed=True))["result"] == "stopped"


async def test_status_and_physical_measurement(mattress, mock_bleak_client):
    run, receiver, coordinator, notify = mattress
    receiver.status = bytes([138]) * 12 + bytes.fromhex("030603000f000102")
    result = await run("status")
    assert result["pressures"][0] == 138 and result["moving"]
    assert result["states"] == (2, 1) and result["presence"] == (True, True)
    assert result["since_movement"] == (513, 0)
    assert result["display"]["pressures_mb"] == [138] * 16
    assert result["firmware"] == "1.2.3" and result["software"] == "1.1.65"
    assert (await run("correct", confirmed=True))["stop_choices"] == ["left", "right", "both"]
    assert len(writes(mock_bleak_client)) == 2
    reading = asyncio.create_task(run("measure", mattress_side="left"))
    async with asyncio.timeout(2):
        while coordinator.controller.live().samples is None:
            await asyncio.sleep(0)
        for i in range(3):
            notify(wire.STATUS, bytes([i]) * 12 + bytes(8))
        for _ in range(5):
            notify(wire.STATUS, bytes(range(12)) + bytes.fromhex("000003000000"))
        assert (await reading)["pressure_change_mb"] == [0, 0, 0, 0, 0, 0, 1, 1, 2, 2, 3, 3]
    assert not writes(mock_bleak_client)


@pytest.mark.parametrize("channel", (wire.PROFILE, wire.SERIAL))
async def test_no_erase_on_new_history_or_late_activity(mattress, mock_bleak_client, channel):
    run, receiver, _, notify = mattress
    options = {"confirmed": True, "saved": True}
    archive = (await run("download"))["archive"]
    assert vectors.ERASE not in writes(mock_bleak_client)
    with pytest.raises(ServiceValidationError):
        await run("erase", confirmed=True, archive=archive)
    assert not writes(mock_bleak_client)
    receiver.history = (*receiver.history[:2], bytes(20))
    with pytest.raises(ServiceValidationError):
        await run("erase", archive=archive, **options)
    assert vectors.ERASE not in writes(mock_bleak_client)
    archive = (await run("download"))["archive"]
    read = mock_bleak_client.read_gatt_char.side_effect

    def active(char):
        if char.uuid == channel:
            notify(wire.STATUS, bytes(13) + b"\2" + bytes(6))
            notify(wire.STATUS, bytes(20))  # Idle again before erase dispatch.
        return read(char)

    mock_bleak_client.read_gatt_char.side_effect = active
    with pytest.raises(ServiceValidationError):
        await run("erase", archive=archive, **options)
    assert vectors.ERASE not in writes(mock_bleak_client)


async def test_missing_half_and_late_callback(mattress, mock_bleak_client, monkeypatch):
    run, receiver, coordinator, notify = mattress
    receiver.history = receiver.history[:2]
    link = coordinator.controller.live()
    monkeypatch.setitem(app.RESPONSE_SECONDS, wire.HISTORY, 0.01)
    with pytest.raises((TimeoutError, HomeAssistantError)):
        await run("download")
    assert link.closed.is_set()
    previous = link.latest
    notify(wire.HISTORY, receiver.history[0])
    notify(wire.STATUS, bytes(20))
    assert link.latest is previous
    assert writes(mock_bleak_client)[-1] == "ff00"


async def test_stop_calibration_and_erase_report_device_failure(mattress, mock_bleak_client):
    run, _, _, notify = mattress
    write = mock_bleak_client.write_gatt_char.side_effect

    async def failed(char, data, **kwargs):
        if char.uuid != wire.SERIAL:
            return await write(char, data, **kwargs)
        notify(char.uuid, bytes.fromhex("ff020000") + bytes([data[4], 255 if data[4] == 1 else 0]))

    mock_bleak_client.write_gatt_char.side_effect = failed
    result = await run(
        "apply_profile",
        confirmed=True,
        mattress_side="both",
        source="saved",
        levels="00112345",
        weight=75.8,
        height=180,
    )
    assert result == {"result": "profile_not_sent", "calibration": {"left": "calibration_failed"}}
    assert writes(mock_bleak_client) == [vectors.CALIBRATION[0][-1]]
    assert (await run("stop_session", confirmed=True, mattress_side="both"))[
        "result"
    ] == "wrong_mode"
    archive = (await run("download"))["archive"]
    assert (await run("erase", confirmed=True, saved=True, archive=archive))[
        "result"
    ] == "erase_failed"


async def test_raw_capture_and_diagnostics(hass, mattress, mock_bleak_client):
    _, _, coordinator, _ = mattress
    runner = BLEDiagnosticRunner(hass, ADDRESS)
    runner._client = mock_bleak_client
    mock_bleak_client.read_gatt_char.side_effect = None
    mock_bleak_client.read_gatt_char.return_value = bytearray(b"Private")
    services = await runner._enumerate_services()
    rows = {row.uuid: row for service in services for row in service.characteristics}
    for uuid in wire.SERVICES:
        assert rows[uuid].read_result["hex"] == REDACTED
        await runner._handle_notification(uuid, b"Private")
        assert runner._notifications[-1].data_hex == REDACTED
    assert (await runner._read_device_information())["serial_number"] == REDACTED
    runner._client = None
    await runner._handle_notification(wire.HISTORY, b"Private")
    assert runner._notifications[-1].data_hex == REDACTED
    assert coordinator.controller.loggable_hex(b"Private") == REDACTED
    for redact in (redact_bundle, redact_data):
        assert redact({"aireloom_adapt_pressure_2": 50})["aireloom_adapt_pressure_2"] == "<int>"
        assert "060504030201" not in str(redact({"uuids": [app.PREFIX + "060504030201"]}))


async def test_setup_offers_mattress_without_connecting(
    hass, mock_bluetooth_service_info, mock_establish_connection
):
    from homeassistant.config_entries import SOURCE_BLUETOOTH

    from custom_components.adjustable_bed.const import DOMAIN
    from tests.form_helpers import select_options

    info = mock_bluetooth_service_info
    info.name = info.device.name = info.advertisement.local_name = "Mattress"
    info.service_uuids = [app.PREFIX + "060504030201"]
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
    )
    assert result["step_id"] == "bluetooth_disambiguate"
    assert "Aireloom Adapt" in select_options(result, "bed_type_choice")["aireloom_adapt"]
    assert not mock_establish_connection.called
    hass.config_entries.flow.async_abort(result["flow_id"])


async def test_routing_refuses_replacement_link(mattress, mock_bleak_client):
    from scripts.wire_inputs import case
    from scripts.wire_snapshot import FakeServices

    run, _, coordinator, notify = mattress
    link = coordinator.controller.live()
    current = link.latest
    mock_bleak_client.services = FakeServices(case("aireloom_adapt")[1])
    notify(wire.STATUS, bytes(20))
    assert link.latest is current
    with pytest.raises(HomeAssistantError):
        await run("apply_profile", confirmed=True, mattress_side="left", levels="12345612")
    assert not writes(mock_bleak_client)


async def test_profile_retries_rejections_only(mattress, mock_bleak_client):
    run, _, _, notify = mattress

    async def reject(char, data, **kwargs):
        assert char.uuid == wire.PROFILE
        notify(char.uuid, bytes.fromhex("fff10000"))

    mock_bleak_client.write_gatt_char.side_effect = reject
    result = await run(
        "apply_profile", confirmed=True, mattress_side="left", source="physical", levels="50412345"
    )
    assert result["result"] == "checksum"
    assert writes(mock_bleak_client) == [vectors.LEFT] * 5


async def test_f1_combines_before_expanding(hass, mock_bleak_client, monkeypatch):
    run, receiver, _, _ = await attach(hass, mock_bleak_client, monkeypatch, "1")
    receiver.status = bytes(range(12)) + b"\1" + bytes(7)
    result = await run("status")
    assert result["display"]["pressures_mb"] == [6, 6, 7, 7, 9, 10, 12, 13]


async def test_correction_aborts_if_pressure_recovers(mattress, mock_bleak_client):
    run, receiver, _, notify = mattress
    receiver.status = bytes([100]) * 12 + bytes(8)
    read = mock_bleak_client.read_gatt_char.side_effect
    reads = 0

    def recovered(char):
        nonlocal reads
        if char.uuid == wire.PROFILE:
            reads += 1
            if reads == 2:
                notify(wire.STATUS, bytes([120]) * 12 + bytes(8))
        return read(char)

    mock_bleak_client.read_gatt_char.side_effect = recovered
    with pytest.raises(ServiceValidationError):
        await run("correct", confirmed=True)
    assert len(writes(mock_bleak_client)) == 1  # Clock only.


@pytest.mark.parametrize("phase", ("quality_high", "quality_low"))
async def test_occupied_sample_cannot_pass_or_trigger_a_retry(mattress, mock_bleak_client, phase):
    run, _, coordinator, notify = mattress
    opts = {"confirmed": True, "empty": True}
    if phase == "quality_low":
        await run("quality_high", **opts)
        await run("quality_wait", **opts)
        _TESTS[coordinator].deadline = 0
        await run("quality_compare", **opts)

    async def occupied(char, data, **kwargs):
        notify(wire.PROFILE, bytes.fromhex("ff010000" + "0a" * 12))
        pressures = bytes([140 if phase == "quality_high" else 10]) * 12
        notify(wire.STATUS, pressures + b"\1" + bytes(7))
        notify(wire.STATUS, pressures + bytes(8))

    mock_bleak_client.write_gatt_char.side_effect = occupied
    with pytest.raises(ServiceValidationError):
        await run(phase, **opts)
    assert len(writes(mock_bleak_client)) == 1
    assert coordinator not in _TESTS


async def test_private_sensors_are_opt_in_and_layout_stays_standalone(hass, mattress):
    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.pairing import build_pair_entry_data

    _, _, coordinator, _ = mattress
    rows = er.async_entries_for_config_entry(er.async_get(hass), coordinator.entry.entry_id)
    sensors = [row for row in rows if "aireloom_adapt_" in row.unique_id]
    assert len(sensors) == 17 and all(row.disabled_by is not None for row in sensors)
    right = {**coordinator.entry.data, "address": "AA:BB:CC:DD:EE:11", "product_type": "3"}
    with pytest.raises(ValueError, match="standalone"):
        build_pair_entry_data(coordinator.entry.data, right, name="Two mattresses")
