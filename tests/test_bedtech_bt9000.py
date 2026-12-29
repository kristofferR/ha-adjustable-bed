"""BedTech app frame vectors, discovery and first-delivered BT9000 status."""

import asyncio
from colorsys import hsv_to_rgb
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak import BleakError
from homeassistant.config_entries import SOURCE_RECONFIGURE
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.bedtech.bt9000 import BT9000Controller
from custom_components.adjustable_bed.codec import cheerssleep as wire
from custom_components.adjustable_bed.codec import richmat
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import CONF_BED_TYPE, CONF_PROTOCOL_VARIANT, DOMAIN
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import bed_type_choice, detect_new_bed
from custom_components.adjustable_bed.light import _light_entities_for
from custom_components.adjustable_bed.media_player import _media_player_entities_for
from custom_components.adjustable_bed.number import _number_entities_for
from custom_components.adjustable_bed.profiles import bedtech as app
from custom_components.adjustable_bed.setup_operation import OperationOutcome
from custom_components.adjustable_bed.setup_questions import setup_profile_for
from custom_components.adjustable_bed.state_keys import (
    LIGHT_LEVEL,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
)
from tests.bedtech_vectors import APP
from tests.form_helpers import past_fitting_apps
from tests.hold_lease_wire import intervals, leased_hold
from tests.test_config_flow import _advance_progress, _fake_connected_client, _patch_gate
from tests.test_detection import _make_service_info


@pytest.mark.parametrize("row", APP["frames"], ids=lambda row: row["id"])
def test_frozen_app_frame(row):
    values = row["inputs"]
    expected = row["expected_bytes"]
    if "token" in values:
        token = values["token"]
        if not token:
            assert expected == "NO_WRITE"
            return
        if row["protocol"] == "P1":
            bank = int(len(token) == 2 and token.startswith("_"))
            frame = richmat.command(ord(token[bank]), bank)
        else:
            frame = app.command(token)
    else:
        match values["builder"]:
            case "rgb" if "hue" in values or "hue_text" in values:
                hue = values["hue"] if "hue" in values else int(values["hue_text"])
                frame = app.rgb(*(value * 255 for value in hsv_to_rgb(hue % 360 / 360, 1, 1)))
            case "rgb":
                frame = app.rgb(values["r"], values["g"], values["b"])
            case "brightness":
                frame = app.brightness(values["value"])
            case "audio":
                frame = app.audio_level(values["channel"], values["value"])
            case "media":
                frame = app.command(app.MEDIA_KEYS[values["key"]])
            case "request_status":
                frame = wire.query(music=True)
            case "switch_bed_bluetooth_audio":
                frame = app.command(app.SWITCH_AUDIO)
            case other:
                pytest.fail(f"Unrecognized vector builder {other}")
    assert frame == bytes.fromhex(expected)


@pytest.mark.parametrize("row", APP["status"], ids=lambda row: row["id"])
def test_frozen_status_parser(row):
    status = wire.bt9000_status(bytes.fromhex(row["input_bytes"]))
    expected = row["expected"]
    if expected is None:
        assert status is None
        return
    assert status is not None
    assert asdict(status) == {
        "rgb": tuple(expected["color"]),
        "brightness": expected["brightness"],
        "music_mode": expected["musicMode"],
        "light_on": expected["lightOn"],
        **{key: expected[key] for key in ("music", "bass", "massage")},
    }
    assert [app.audio_percent(level) for level in (status.music, status.bass, status.massage)] == (
        row["expected_display_levels"]
    )


@pytest.mark.parametrize("uuid", [wire.SERVICE, wire.WRITE, wire.NOTIFY, "3587"])
def test_bt9000_discovery_offers_a_model_on_full_uuids_without_claiming_remacro(uuid):
    result = detect_new_bed(_make_service_info("Unnamed receiver", service_uuids=[uuid.upper()]))
    if uuid == "3587":
        assert result.bed_type != "bedtech" and "bedtech" not in (result.ambiguous_types or [])
        return
    if uuid == wire.SERVICE:
        assert result.bed_type == "remacro"
        assert "bedtech" in result.ambiguous_types
    else:
        assert result.bed_type == "bedtech" or "bedtech" in (result.ambiguous_types or [])
    assert result.variant is None
    profile = setup_profile_for({CONF_BED_TYPE: "bedtech", CONF_PROTOCOL_VARIANT: app.BT9000})
    assert profile is not None
    assert profile.owns["disable_angle_sensing"] and profile.owns["has_massage"]


def test_unlisted_company_on_the_shared_service_still_offers_bt9000():
    result = detect_new_bed(_make_service_info(
        "Unnamed receiver", service_uuids=[wire.SERVICE], manufacturer_data={65535: b""},
    ))
    assert result.bed_type == "remacro"
    assert "bedtech" in result.ambiguous_types


async def test_discovery_offers_bt9000_alongside_existing_receivers(hass, monkeypatch):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": "bluetooth"}
    flow._discovery_info = _make_service_info("Receiver", service_uuids=[wire.SERVICE])
    finish = AsyncMock(return_value={"type": "create_entry"})
    monkeypatch.setattr(flow, "_finish_with_verify", finish)
    form = await flow.async_step_bluetooth_confirm()
    assert form["step_id"] == "bluetooth_disambiguate"
    schema = form["data_schema"]
    assert schema is not None
    schema({"bed_type_choice": "bedtech"})
    form = await flow.async_step_bluetooth_disambiguate({"bed_type_choice": "bedtech"})
    assert form["step_id"] == "bluetooth_confirm"
    selected = {CONF_BED_TYPE: bed_type_choice("bedtech", app.BT9000)}
    schema = form["data_schema"]
    assert schema is not None
    schema(selected)
    form = await flow.async_step_bluetooth_confirm(selected)
    assert form["step_id"] == "finish_settings"
    await flow.async_step_finish_settings({CONF_NAME: "Receiver"})
    entry = finish.await_args.args[0]
    assert entry[CONF_PROTOCOL_VARIANT] == app.BT9000
    assert entry["has_massage"] is True


def _bedtech_probe_client(advertised):
    client = _fake_connected_client()
    client.write_gatt_char = AsyncMock()
    client.start_notify = AsyncMock()
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    if advertised == "empty":
        client.services = []
    elif advertised.startswith("bt9000"):
        chars = [SimpleNamespace(uuid=wire.WRITE, properties=["write"])]
        if advertised == "bt9000":
            chars.append(SimpleNamespace(uuid=wire.NOTIFY, properties=["indicate"]))
        client.services = [SimpleNamespace(uuid=wire.SERVICE, characteristics=chars)]
    else:
        properties = (
            ["write"] if advertised == "legacy_write_only" else ["write", "write-without-response"]
        )
        client.services = [
            SimpleNamespace(
                uuid="0000fee9-0000-1000-8000-00805f9b34fb",
                characteristics=[
                    SimpleNamespace(
                        uuid="d44bc439-abfd-45a2-b575-925416129600",
                        properties=properties,
                    )
                ],
            )
        ]
    return client


@pytest.mark.parametrize(
    "selected,advertised,valid",
    [
        ("bt9000", "bt9000", True),
        ("bt3000", "bt3000", True),
        ("auto", "legacy_write_only", True),
        ("bt9000", "bt3000", False),
        ("bt3000", "bt9000", False),
        ("auto", "bt9000", False),
        ("bt9000", "bt9000_missing_notify", False),
        ("bt9000", "empty", False),
        ("bt3000", "empty", False),
    ],
)
async def test_setup_verifies_the_selected_bedtech_gatt_without_movement(
    hass,
    monkeypatch,
    selected,
    advertised,
    valid,
):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": "user"}
    flow._pending_entry = {
        CONF_ADDRESS: "AA:BB:CC:DD:EE:01",
        CONF_BED_TYPE: "bedtech",
        CONF_NAME: "BedTech",
        CONF_PROTOCOL_VARIANT: selected,
    }
    client = _bedtech_probe_client(advertised)
    create_entry = AsyncMock(return_value={"type": FlowResultType.CREATE_ENTRY})
    monkeypatch.setattr(flow, "_async_create_selected_app_entry", create_entry)
    flow._async_start_probe_operation()
    with (
        _patch_gate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch(
            "custom_components.adjustable_bed.config_flow.discover_services",
            AsyncMock(return_value=advertised != "empty"),
        ),
        patch(
            "custom_components.adjustable_bed.config_flow.read_ble_device_info",
            AsyncMock(return_value=(None, None)),
        ),
    ):
        result = await flow._async_probe_worker()
    client.write_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()
    client.disconnect.assert_awaited_once()
    assert result.payload.bedtech_transport_valid is valid
    assert (result.outcome is OperationOutcome.SUCCESS) is valid

    flow.operation.result = result
    form = await flow.async_step_verify_connection()
    assert form["step_id"] == "verify_connection"
    if not valid:
        assert "selected BedTech model" in form["description_placeholders"]["capabilities"]
        denied = await flow.async_step_verify_connection({"action": "finish"})
        assert denied["type"] is FlowResultType.FORM
        create_entry.assert_not_awaited()
    else:
        complete = await flow.async_step_verify_connection({})
        assert complete["type"] is FlowResultType.CREATE_ENTRY
        create_entry.assert_awaited_once()


@pytest.mark.parametrize(
    ("saved", "selected", "advertised", "expected"),
    [
        ("bt3000", "bt9000", "bt9000", "migration_confirm"),
        ("bt3000", "bt9000", "bt3000", "migration_check_failed"),
        ("bt3000", "bt9000", "empty", "migration_check_failed"),
        ("bt9000", "bt3000", "bt9000", "migration_check_failed"),
        ("bt9000", "bt3000", "bt3000", "migration_confirm"),
    ],
)
async def test_reconfigure_checks_bedtech_model_before_apply(
    hass, enable_custom_integrations, saved, selected, advertised, expected,
):
    address = "AA:BB:CC:DD:EE:01"
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="BedTech",
        unique_id=address,
        version=5,
        data={
            CONF_ADDRESS: address,
            CONF_BED_TYPE: "bedtech",
            CONF_NAME: "BedTech",
            CONF_PROTOCOL_VARIANT: saved,
        },
    )
    entry.add_to_hass(hass)
    manager = hass.config_entries.flow
    result = await manager.async_init(
        DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
    )
    result = await past_fitting_apps(hass, result)
    assert result["step_id"] == "reconfigure_bed_type"
    flow_id = result["flow_id"]
    client = _bedtech_probe_client(advertised)
    connect = AsyncMock(return_value=client)

    with (
        patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=True),
        _patch_gate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", connect),
        patch(
            "custom_components.adjustable_bed.config_flow.discover_services",
            AsyncMock(return_value=True),
        ),
        patch(
            "custom_components.adjustable_bed.config_flow.read_ble_device_info",
            AsyncMock(return_value=(None, None)),
        ),
    ):
        result = await manager.async_configure(
            flow_id, {CONF_BED_TYPE: bed_type_choice("bedtech", selected)},
        )
        if result["step_id"] == "reconfigure_route":
            result = await manager.async_configure(flow_id, {CONF_PROTOCOL_VARIANT: selected})
        assert result["step_id"] == "profile_questions"
        result = await manager.async_configure(flow_id, {CONF_PROTOCOL_VARIANT: selected})
        assert result["step_id"] == "migration_check"
        assert result["type"] is FlowResultType.SHOW_PROGRESS
        result = await _advance_progress(hass, result)

    connect.assert_awaited_once()
    assert connect.await_args.kwargs["use_services_cache"] is False
    client.disconnect.assert_awaited_once()
    client.write_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()
    assert result["step_id"] == expected
    if expected == "migration_check_failed":
        assert "selected BedTech model" in result["description_placeholders"]["detail"]
    assert entry.data[CONF_PROTOCOL_VARIANT] == saved
    manager.async_abort(flow_id)


@pytest.mark.parametrize("subscribe_fails", [False, True])
async def test_status_uses_first_decodable_delivered_packet_per_link(hass, subscribe_fails):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:06",
            CONF_BED_TYPE: "bedtech",
            CONF_PROTOCOL_VARIANT: "bt9000",
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    bed = coordinator._controller = BT9000Controller(coordinator)
    client = coordinator._client = MagicMock()
    release_descriptor = asyncio.Event()
    started = asyncio.Event()
    received = []
    report = bytearray.fromhex(APP["status"][1]["input_bytes"])

    async def subscribe(uuid, receive):
        assert uuid == wire.NOTIFY
        received.append(receive)
        started.set()
        await release_descriptor.wait()
        if subscribe_fails:
            raise BleakError("Descriptor rejected")

    client.start_notify = AsyncMock(side_effect=subscribe)
    bed._write_gatt_with_retry = AsyncMock()
    task = asyncio.create_task(bed.start_notify())
    await started.wait()
    await asyncio.sleep(0)
    bed._write_gatt_with_retry.assert_awaited_once()
    received[0](None, report)  # The descriptor is still pending.
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is None
    release_descriptor.set()
    await task
    await bed.start_notify()
    bed._write_gatt_with_retry.assert_awaited_once()
    client.start_notify.assert_awaited_once()

    received[0](None, report[:16])
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is None
    received[0](None, report)
    if subscribe_fails:
        assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is None
        return
    received[0](None, bytearray(17))
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is True
    (light,) = _light_entities_for(hass, coordinator)
    (speaker,) = _media_player_entities_for(hass, coordinator)
    assert light.is_on and light.rgb_color == (6, 7, 8)
    assert speaker.volume_level == 0.5
    levels = {
        number.unique_id: number.native_value for number in _number_entities_for(hass, coordinator)
    }
    assert any(key.endswith("bt9000_bass") and value == 26 for key, value in levels.items())
    assert any(
        key.endswith("bt9000_sonic_massage") and value == 100 for key, value in levels.items()
    )
    bed.on_disconnect()
    received[0](None, bytearray(17))
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is True


async def test_delayed_initial_status_fills_untouched_fields_after_rgb_command(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:06",
            CONF_BED_TYPE: "bedtech",
            CONF_PROTOCOL_VARIANT: "bt9000",
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    bed = coordinator._controller = BT9000Controller(coordinator)
    client = coordinator._client = MagicMock(
        is_connected=True, start_notify=AsyncMock(), write_gatt_char=AsyncMock(),
    )
    await bed.start_notify()
    await bed.set_light_color_with_level((9, 34, 101), 50)
    _, receive = client.start_notify.await_args.args
    receive(None, bytearray.fromhex("abcd00110102031908092d5affee000000"))

    state = coordinator.controller_state
    assert state.get(UNDER_BED_LIGHTS_ON) is True
    assert state.get(UNDER_BED_LIGHTS_RGB) == (9, 34, 101)
    assert state.get(LIGHT_LEVEL) == 50
    (speaker,) = _media_player_entities_for(hass, coordinator)
    assert speaker.volume_level == 0.1


@pytest.mark.parametrize("end", ["stop", "expire"])
async def test_bt9000_leased_bluetooth_audio_stops_refresh_without_release(end):
    async def switch(bed):
        await bed.hold_control("bt9000_switch_audio", 1000)

    hold = await leased_hold("bedtech", switch, variant="bt9000", end_after_s=2, end=end)
    assert len(hold.held) >= 20 and intervals(hold.held) == {100}
    assert not hold.after
    assert {write.data.hex() for write in hold.held} == {"ee010500000c0c00c0"}
