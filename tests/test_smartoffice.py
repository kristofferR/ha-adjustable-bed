"""Set up each SmartOffice route and exercise Home Assistant's real controls."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.config_entries import SOURCE_BLUETOOTH, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.codec import (
    okin_cb37,
    okin_dotbase,
    smartoffice_desk,
    smartoffice_tv,
)
from custom_components.adjustable_bed.command_scheduler import current_command_context
from custom_components.adjustable_bed.const import CONF_BLE_DEVICE_NAME, CONF_PROTOCOL_VARIANT
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedCommandTimedOutError, BedNotConnectedError
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.pairing_candidates import active_pairing_candidates
from custom_components.adjustable_bed.profiles import smartoffice as app
from scripts.wire_beds import Route
from scripts.wire_beds.smartoffice import SmartOffice, build
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices
from tests.fake_mattress import ADDRESS, Setup
from tests.form_helpers import complete, form_answers, select_options
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _patch_gate
from tests.test_setup_routes import ADDRESS as TYPED_ADDRESS
from tests.test_setup_routes import _typed

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")

_OFFICE = (
    ("dot_desk", "BLE#100", ("height",)),
    ("desk_bt", "Desk_BT_100", ("height",)),
    ("topsky", "TOPSKYTV100", ("tilt", "rotation")),
    ("topsky_73p", "TopSky-73P100", ("tilt",)),
    ("dot_tv", "DotTV100", ("tilt", "rotation")),
)
_TV_CALIBRATE = "aea70418001cbcb7"
_TV_CALIBRATION_STOP = "aea70419001dbcb7"
_TV_RECALL = "aea70417001bbcb7"
_TV_STOP = "aea704400044bcb7"
_MOVEMENT = {
    "height": ("0000aa1010000055", "0000aa1020000055", ["0000aa1040000055"]),
    "tilt": ("aea704100014bcb7", "aea704110015bcb7", ["aea704400044bcb7"] * 3),
    "rotation": ("aea704130017bcb7", "aea704120016bcb7", ["aea704400044bcb7"] * 3),
}
_SHARED = [
    ("SMARTBED0", "cb24"),
    ("sMaRtBeD94", "cb37"),
    ("SMARTBEDb600", "cb37"),
    ("STAR254202", "cb25"),
    ("STAR254201", "cb25"),
    ("STAR25100", "cb25"),
    ("STAR254205", "f23"),
    ("STAR255401", "f23"),
    ("STAR254203", "f23"),
    ("STAR254257", "f23"),
    ("STAR255402", "f23"),
    ("STAR255403", "f23"),
    ("elevate0", "elevate"),
    ("as_ble0", "dotbase"),
    ("FLX_AUDIO0", "dotbase"),
    ("FLX_RUSH0", "dotbase"),
    ("KuKa0", "dotbase"),
    ("SOFA-OKIN0", "dotbase"),
    ("yoga0", "dotbase"),
    ("YOGA_50", "dotbase"),
    ("Dot_BLE_000", "notify_only"),
    ("DOT_BLE_010", "notify_only"),
    ("DOT_BLE_020", "notify_only"),
    ("DOT_BLE_030", "notify_only"),
    ("palliser0", "notify_only"),
]


def _name(info, name, address=ADDRESS):
    info.name = name
    info.raw = None
    info.advertisement = None
    info.manufacturer_data = {}
    info.device.name = name
    info.address = info.device.address = address
    return info


@pytest.mark.parametrize(("variant", "name", "axes"), _OFFICE)
async def test_direct_discovery_and_setup(
    hass,
    mock_bleak_client,
    mock_bluetooth_service_info,
    variant,
    name,
    axes,
):
    info = _name(mock_bluetooth_service_info, name)
    if variant == "topsky_73p":
        info.raw = bytes.fromhex("0708546f70536b79")  # Short local name "TopSky"
    found = detect_bed_type_detailed(info)
    assert (found.bed_type, found.variant) == ("smartoffice", variant)
    result = await hass.config_entries.flow.async_init(
        "adjustable_bed",
        context={"source": SOURCE_BLUETOOTH},
        data=info,
    )
    assert result["step_id"] == "bluetooth_confirm"
    assert form_answers(result, 0)["bed_type"] == f"smartoffice:{variant}"
    assert "smartoffice:shared" not in select_options(result, "bed_type")
    sid = "smartoffice" if variant == "dot_desk" else f"smartoffice:{variant}"
    result = await _finish_probe(hass, result, mock_bleak_client, info, sid)
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_PROTOCOL_VARIANT] == variant
    assert result["data"]["motor_count"] == len(axes)


async def _finish_probe(hass, result, client, info, layout_id, answers=None):
    client.address = info.address
    client.services = FakeServices(case(layout_id)[1])

    async def disconnect():
        client.is_connected = False

    client.disconnect.side_effect = disconnect
    with (
        _patch_gate("hci0", -55),
        patch(
            "custom_components.adjustable_bed.config_flow.bluetooth.async_last_service_info",
            return_value=info,
        ),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock()),
    ):
        result = await complete(hass, result, answers)
        result = await _advance_progress(hass, result)
    assert result["step_id"] == "verify_connection"
    client.disconnect.assert_awaited()
    return result


async def _office_setup(hass, client, variant, name):
    sid = "smartoffice" if variant == "dot_desk" else f"smartoffice:{variant}"
    scenario, layout = case(sid)
    recipe = build(Route("smartoffice", variant, sid, layout, scenario.entry_data))
    assert recipe is not None
    # The common Bluetooth fixture keeps this scan record through reloads and reconnects.
    assert isinstance(bluetooth.async_last_service_info, MagicMock)
    bluetooth.async_last_service_info.return_value = _name(MagicMock(), name)
    setup = Setup(
        hass,
        client,
        recipe.bed,
        sid,
        {
            "bed_type": "smartoffice",
            CONF_PROTOCOL_VARIANT: variant,
            CONF_BLE_DEVICE_NAME: name,
        },
    )
    return await setup.start()


async def _button_entity(setup, key):
    unique_id = setup.coordinator.entity_unique_id(key)
    row = next(row for row in setup.rows() if row.unique_id == unique_id)
    if row.disabled:
        er.async_get(setup.hass).async_update_entity(row.entity_id, disabled_by=None)
        assert await setup.hass.config_entries.async_reload(setup.entry.entry_id)
        await setup.hass.async_block_till_done()
    return row.entity_id


async def _press(setup, key, *, confirmed=False):
    data = {"entity_id": await _button_entity(setup, key)}
    if confirmed:
        data["confirmed"] = True
    setup.client.write_gatt_char.reset_mock()
    await setup.hass.services.async_call(
        "adjustable_bed" if confirmed else "button",
        "press_confirmed" if confirmed else "press",
        data,
        blocking=True,
    )
    return setup.writes


@pytest.mark.parametrize(("variant", "name", "axes"), _OFFICE)
async def test_loaded_office_entities_send_proven_sequences(
    hass,
    mock_bleak_client,
    variant,
    name,
    axes,
):
    bed = await _office_setup(hass, mock_bleak_client, variant, name)
    desk = axes == ("height",)
    assert {key for key in bed.keys("cover") if key and key.startswith("smartoffice_")} == {
        f"smartoffice_{axis}" for axis in axes
    }
    assert bed.writes == (["0000aa1000000055"] * 2 if variant == "desk_bt" else [])
    if desk:
        assert float(bed.state("sensor", "desk_height").state) == 100
    if not desk:
        bed.notify(app.UART_GATT[2], bytes.fromhex("aea7ff0000000100a5"))
        await hass.async_block_till_done()
        assert bed.state("cover", "smartoffice_tilt").state == "closing"
        if "rotation" in axes:
            assert bed.state("cover", "smartoffice_rotation").state == "opening"
    for axis in axes:
        up, down, stop = _MOVEMENT[axis]
        for service, command in (("open_cover", up), ("close_cover", down)):
            frames = await bed.call("cover", service, f"smartoffice_{axis}")
            assert len(frames) > len(stop)
            assert frames[: -len(stop)] == [command] * (len(frames) - len(stop))
            assert frames[-len(stop) :] == stop
        assert await bed.call("cover", "stop_cover", f"smartoffice_{axis}") == stop
    if desk:
        assert float(bed.state("sensor", "desk_height").state) == bed.bed.height
        for slot in (1, 2, 3):
            assert await _press(bed, f"preset_memory_{slot}") == [f"0000aa103{slot}000055"]
            assert await bed.action("save_preset", preset=slot) == [f"0000aa106{slot}000055"]
        assert await bed.call(
            "select", "select_option", "smartoffice_desk_unit", option="inch"
        ) == ["0000aa1082000055"]
        assert bed.state("select", "smartoffice_desk_unit").state == "inch"
        assert await bed.call("select", "select_option", "smartoffice_desk_unit", option="cm") == [
            "0000aa1081000055"
        ]
        with pytest.raises(ServiceValidationError):
            await _press(bed, "smartoffice_desk_reset")
        assert bed.writes == []
        assert await _press(bed, "smartoffice_desk_reset", confirmed=True) == ["0000aa1050000055"]
        return

    assert not any(key == "preset_memory_2" for key in bed.keys("button"))
    assert (
        await _press(bed, "preset_memory_1") == ["aea70417001bbcb7"] * 2 + ["aea704400044bcb7"] * 2
    )
    with pytest.raises(ServiceValidationError):
        await bed.action("save_preset", preset=1)
    assert bed.writes == []
    assert (
        await bed.action("save_preset", preset=1, confirmed=True)
        == ["aea70416001abcb7"] * 2 + ["aea704400044bcb7"] * 2
    )
    assert (
        sum(
            row.unique_id == bed.coordinator.entity_unique_id("program_memory_1")
            for row in bed.rows()
        )
        == 1
    )
    with pytest.raises(ServiceValidationError):
        await _press(bed, "program_memory_1")
    assert bed.writes == []
    assert await _press(bed, "program_memory_1", confirmed=True) == (
        ["aea70416001abcb7"] * 2 + ["aea704400044bcb7"] * 2
    )
    for key in ("smartoffice_home", "smartoffice_calibrate"):
        with pytest.raises(ServiceValidationError):
            await _press(bed, key)
        assert bed.writes == []
    assert (
        await _press(bed, "smartoffice_home", confirmed=True)
        == ["aea704400044bcb7"] * 2 + ["aea70419001dbcb7"] * 2
    )
    assert await _press(bed, "smartoffice_calibrate", confirmed=True) == [
        "aea70418001cbcb7"
    ] * 3 + ["aea70419001dbcb7"]
    assert (
        await _press(bed, "smartoffice_toggle_mode")
        == ["aea704140018bcb7"] * 6 + ["aea704400044bcb7"] * 2
    )
    assert bed.coordinator.controller_state["smartoffice_tv_mode"] == "auto"


@pytest.mark.parametrize(("name", "peer"), _SHARED)
async def test_exact_local_name_reaches_only_its_shared_startup(
    hass,
    mock_bleak_client,
    mock_bluetooth_service_info,
    monkeypatch,
    name,
    peer,
):
    assert app.shared_setup(name, {}) == peer
    info = _name(mock_bluetooth_service_info, name)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.smartoffice.bluetooth.async_last_service_info",
        lambda *_args, **_kwargs: info,
    )
    sid = {
        "cb24": "smartbed0",
        "cb25": "star254202",
        "f23": "star254205",
        "cb37": "smartbed7123",
        "elevate": "elevate100",
        "dotbase": "as_ble100",
        "notify_only": "palliser100",
    }[peer]
    scenario = f"smartoffice:shared:{sid}"
    receiver = SmartOffice("shared", app.UART_GATT[1], app.UART_GATT[2], peer, b"STAR")
    bed = await Setup(
        hass,
        mock_bleak_client,
        receiver,
        scenario,
        {
            "bed_type": "smartoffice",
            CONF_PROTOCOL_VARIANT: "shared",
            CONF_BLE_DEVICE_NAME: ADDRESS if name == "STAR255403" else name,
        },
    ).start()
    assert not bed.keys("cover")
    assert mock_bleak_client.start_notify.await_count == 1
    if peer in ("cb25", "f23", "elevate"):
        assert bed.writes[0] == "5a0b00a5"
        assert len(bed.writes) == (2 if peer == "f23" else 1)
        assert len(mock_bleak_client.read_gatt_char.await_args_list) == (
            1 if peer == "elevate" else 2
        )
        if peer == "f23":
            assert (await bed.action("sync_clock"))[0].startswith("5a1407")
    elif peer == "cb37":
        await asyncio.sleep(0.25)
        assert bed.writes[0] == "2a000005810901ffff00002225124b"
        assert bed.writes[1].startswith("aa0000030108")
        assert bed.writes[2:] == [
            "2a0000058200",
            "2a000005810902ffff00002225124b",
            "2a000005810904ffff00002225124b",
        ]
        mock_bleak_client.write_gatt_char.reset_mock()
        bed.notify(app.UART_GATT[2], bytes.fromhex("2a00000581030601000000000000000000000000"))
        await asyncio.sleep(0.15)
        assert bed.writes == []
        assert (await bed.action("sync_clock"))[0].startswith("aa0000030108")
    elif peer == "dotbase":
        assert bed.writes == ["a55a290100011603"]
    else:
        assert bed.writes == []


async def test_shared_setup_asks_for_exact_ble_target(
    hass, mock_bleak_client, mock_bluetooth_service_info
):
    result = await _typed(hass, "smartoffice:shared")
    assert result["step_id"] == "finish_settings"
    info = _name(mock_bluetooth_service_info, "STAR254205", TYPED_ADDRESS)
    result = await _finish_probe(
        hass,
        result,
        mock_bleak_client,
        info,
        "smartoffice:shared:star254205",
        {"finish_settings": {CONF_BLE_DEVICE_NAME: "STAR254205"}},
    )
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_BLE_DEVICE_NAME] == "STAR254205"
    assert result["data"][CONF_PROTOCOL_VARIANT] == "shared"


@pytest.mark.parametrize(
    "name", ("SLEEPSTAR", "SLEEPBT", "CON_NET_BT", "OKIN00", "SMARTBED7404", "unknown")
)
def test_excluded_or_unmatched_names_do_not_create_a_smartoffice_writer(name):
    assert app.office_model(name) is None
    assert app.shared_setup(name, {}) is None


def test_frozen_codec_boundaries():
    assert smartoffice_tv.frame(0xFD, b"\x07").hex() == "aea704fd0701bcb7"
    assert smartoffice_tv.frame(0x1A).hex() == "aea7041a001ebcb7"
    assert smartoffice_tv.frame(0x1C).hex() == "aea7041c0020bcb7"
    assert okin_dotbase.QUERY_VERSION.hex() == "a55a290100011603"
    clock = datetime(2026, 12, 29, 13, 14, 15, tzinfo=timezone(timedelta(hours=-5, minutes=-30)))
    assert app.clock_frame(app.SharedSetup.CB37, clock).hex() == "aa00000301081a0c1d020d0e0ffb"
    assert (
        app.clock_frame(
            app.SharedSetup.CB37, clock.replace(tzinfo=timezone(timedelta(hours=1)))
        ).hex()
        == "aa00000301081a0c1d020d0e0f01"
    )
    assert app.clock_frame(app.SharedSetup.F23, clock).hex() == "5a14074a0c1d020d0e0fa5"
    assert okin_cb37.configuration_notice(
        bytes.fromhex("2a00000581030601000000000000000000000000")
    ) == (1, 6)


def test_desk_notices_are_independently_debounced():
    parser = smartoffice_desk.DeskParser()
    assert parser.feed(bytes.fromhex("aa0a010203"), 1) == smartoffice_desk.DeskNotice(
        123, "cm", "normal"
    )
    assert parser.feed(bytes.fromhex("aa0a04150255"), 1) == smartoffice_desk.DeskNotice(
        45.2, "inch", "normal"
    )
    for tag, status in (
        (0x0E, "duty_cycle_timeout"),
        (0x1E, "temperature_high"),
        (0x2E, "overweight"),
        (0x3E, "short_circuit"),
        *((0xE0 + n, f"error_{n}") for n in range(1, 10)),
    ):
        packet = bytes((0xAA, tag))
        assert parser.feed(packet, 2) == smartoffice_desk.DeskNotice(status=status)
        assert parser.feed(packet, 2.1) is None
    assert parser.feed(bytes.fromhex("aa0a0102"), 3) == smartoffice_desk.DeskNotice()
    assert parser.feed(bytes.fromhex("aa7f"), 3) == smartoffice_desk.DeskNotice()


def test_tv_early_reports_do_not_rearm_the_cache():
    parser = smartoffice_tv.TvParser()
    normal = bytes.fromhex("aea700ff00020201a5")
    assert parser.feed(normal, 0) == smartoffice_tv.TvNotice("normal", "stopped", "stopped", "auto")
    assert parser.feed(b"\xae", 0.3) is None
    assert parser.feed(bytes.fromhex("aea700ff000202"), 0.5) == smartoffice_tv.TvNotice(
        "normal", "stopped", "stopped", None
    )
    assert parser.feed(bytes.fromhex("aea700ff04020201"), 0.8) == smartoffice_tv.TvNotice(
        "overload", "stopped", "stopped", "auto"
    )
    assert parser.feed(normal, 1.199) is None
    assert parser.feed(normal, 1.2) is not None


@pytest.mark.parametrize(
    ("notification", "status"),
    (
        ("aea700ff000202", "normal"),
        ("aea700ff02020201", "normal"),
        ("aea700ff030202", "motor_disconnected"),
        ("aea700ff04020201", "overload"),
    ),
)
async def test_calibration_exit_through_a_short_notification(
    hass,
    mock_bleak_client,
    notification,
    status,
):
    bed = await _office_setup(hass, mock_bleak_client, "topsky", "TOPSKYTV100")
    original = mock_bleak_client.write_gatt_char.side_effect

    async def write(char, data, **kwargs):
        await original(char, data, **kwargs)
        if data.hex() == "aea70418001cbcb7" and bed.bed.calibration_writes == 2:
            bed.notify(app.UART_GATT[2], bytes.fromhex(notification))

    mock_bleak_client.write_gatt_char.side_effect = write
    if status == "normal":
        assert await _press(bed, "smartoffice_calibrate", confirmed=True) == [
            "aea70418001cbcb7",
            "aea70418001cbcb7",
            "aea70419001dbcb7",
        ]
    else:
        with pytest.raises(ServiceValidationError, match="fault during calibration"):
            await _press(bed, "smartoffice_calibrate", confirmed=True)
        assert bed.writes == ["aea70418001cbcb7"] * 2
    assert bed.coordinator.controller_state["smartoffice_tv_status"] == status
    if len(bytes.fromhex(notification)) == 8:
        # The STOP can publish a newer mode report on the successful exit.
        expected = "manual" if status == "normal" else "auto"
        assert bed.coordinator.controller_state["smartoffice_tv_mode"] == expected


async def test_stopping_calibration_sends_only_its_own_release(hass, mock_bleak_client):
    bed = await _office_setup(hass, mock_bleak_client, "dot_tv", "DotTV100")
    original = mock_bleak_client.write_gatt_char.side_effect
    started = asyncio.Event()

    async def write(char, data, **kwargs):
        await original(char, data, **kwargs)
        if data.hex() == "aea70418001cbcb7":
            started.set()

    mock_bleak_client.write_gatt_char.side_effect = write
    task = asyncio.create_task(_press(bed, "smartoffice_calibrate", confirmed=True))
    await asyncio.wait_for(started.wait(), 2)
    device = next(row.device_id for row in bed.rows() if row.device_id)
    await hass.services.async_call(
        "adjustable_bed", "stop_all", {"device_id": device}, blocking=True
    )
    await asyncio.gather(task, return_exceptions=True)
    assert bed.writes == ["aea70418001cbcb7", "aea70419001dbcb7"]


@pytest.mark.parametrize(
    ("variant", "advertisement", "target"),
    (
        ("shared", "SLEEPSTAR", "SLEEPSTAR"),
        ("shared", "STAR254205", "STAR254257"),
        ("topsky", "Desk_BT_100", "Desk_BT_100"),
        ("topsky", None, "TopSkyTV100"),
        ("topsky", "", "TopSkyTV100"),
    ),
)
async def test_mismatched_or_excluded_target_creates_no_writer(
    hass,
    mock_bleak_client,
    mock_bluetooth_service_info,
    monkeypatch,
    variant,
    advertisement,
    target,
):
    info = None if advertisement is None else _name(mock_bluetooth_service_info, advertisement)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.smartoffice.bluetooth.async_last_service_info",
        lambda *_args, **_kwargs: info,
    )
    bed = Setup(
        hass,
        mock_bleak_client,
        SmartOffice(variant, *app.UART_GATT[1:], "", b""),
        "smartoffice:topsky",
        {"bed_type": "smartoffice", CONF_PROTOCOL_VARIANT: variant, CONF_BLE_DEVICE_NAME: target},
    )
    bed.entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(bed.entry.entry_id)
    mock_bleak_client.start_notify.assert_not_awaited()
    mock_bleak_client.write_gatt_char.assert_not_awaited()


def test_wire_clocks_cover_both_instants() -> None:
    from scripts import wire_store

    scenarios = wire_store.load(family="smartoffice")["scenarios"]
    clocks = {
        "smartbed7123": ("aa00000301081a01020503040500", "aa00000301081a07100402133805"),
        **dict.fromkeys(
            ("star254205", "star254257", "star255402"),
            ("5a14074a010205030405a5", "5a14074a071004021338a5"),
        ),
    }
    for peer, (first, second) in clocks.items():
        case = scenarios[f"smartoffice:shared:{peer}"]
        assert case["commands"]["sync_clock"]["writes"][0][3] == first
        assert case["info"]["second"]["commands"]["sync_clock"]["writes"][0][3] == second


@pytest.mark.parametrize(
    ("variant", "name", "layout", "target", "local"),
    (
        ("dot_desk", "BLE#100", "smartoffice:desk_bt", "BLE#100", None),
        ("topsky", "Desk_BT_100", "smartoffice:topsky", "Desk_BT_100", None),
        ("topsky", "", "smartoffice:topsky", "TopSkyTV100", None),
        ("shared", "STAR254205", "smartoffice:shared:star254205", "STAR254257", None),
        ("shared", "STAR254205", "smartoffice:shared:smartbed7123", "STAR254205", "SMARTBED7123"),
    ),
)
async def test_setup_probe_prevents_saving_an_incompatible_receiver(
    hass,
    mock_bleak_client,
    mock_bluetooth_service_info,
    variant,
    name,
    layout,
    target,
    local,
):
    result = await _typed(hass, f"smartoffice:{variant}")
    info = _name(mock_bluetooth_service_info, name, TYPED_ADDRESS)
    if local:
        info.raw = bytes((len(local) + 1, 9)) + local.encode("ascii")
    verify = await _finish_probe(
        hass,
        result,
        mock_bleak_client,
        info,
        layout,
        {"finish_settings": {CONF_BLE_DEVICE_NAME: target}},
    )
    assert (
        "lacks its write and status channels" in verify["description_placeholders"]["capabilities"]
    )
    action = verify["data_schema"].schema["action"]
    assert set(action.config["options"]) == {"retry", "change_app"}
    with pytest.raises(InvalidData, match="action"):
        await hass.config_entries.flow.async_configure(verify["flow_id"], {"action": "finish"})
    corrected = await hass.config_entries.flow.async_configure(
        verify["flow_id"], {"action": "change_app"}
    )
    assert corrected["step_id"] == "select_app"
    assert not hass.config_entries.async_entries("adjustable_bed")
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    mock_bleak_client.start_notify.assert_not_awaited()


@pytest.mark.parametrize(("variant", "name", "_axes"), _OFFICE[2:])
async def test_new_cover_movement_releases_preempted_tv_recall_first(
    hass,
    mock_bleak_client,
    variant,
    name,
    _axes,
):
    bed = await _office_setup(hass, mock_bleak_client, variant, name)
    first_recall = asyncio.Event()
    finish_write = asyncio.Event()
    original = mock_bleak_client.write_gatt_char.side_effect
    recall_context = None

    async def write(char, data, **kwargs):
        nonlocal recall_context
        await original(char, data, **kwargs)
        if data.hex() == "aea70417001bbcb7":
            recall_context = current_command_context()
            first_recall.set()
            await finish_write.wait()

    mock_bleak_client.write_gatt_char.side_effect = write
    recall = asyncio.create_task(_press(bed, "preset_memory_1"))
    try:
        await asyncio.wait_for(first_recall.wait(), 2)
        assert recall_context is not None
        move = asyncio.create_task(
            hass.services.async_call(
                "cover",
                "open_cover",
                {"entity_id": bed.entity("cover", "smartoffice_tilt")},
                blocking=True,
            )
        )
        await asyncio.wait_for(recall_context.cancel_event.wait(), 2)
        assert bed.writes == ["aea70417001bbcb7"]
    finally:
        finish_write.set()
    await asyncio.gather(recall, move)
    assert bed.writes[:4] == [
        "aea70417001bbcb7",
        "aea704400044bcb7",
        "aea704400044bcb7",
        "aea704100014bcb7",
    ]
    assert bed.writes.count("aea70417001bbcb7") == 1


async def test_select_cannot_acknowledge_cached_units_or_a_non_height_report(
    hass, mock_bleak_client
):
    bed = await _office_setup(hass, mock_bleak_client, "dot_desk", "BLE#100")
    assert bed.state("select", "smartoffice_desk_unit").state == "cm"

    async def without_height(_char, _data, **_kwargs):
        bed.notify(app.DESK_GATT[2], b"\xaa\x7f")

    mock_bleak_client.write_gatt_char.side_effect = without_height
    with pytest.raises(BedCommandTimedOutError):
        await bed.call("select", "select_option", "smartoffice_desk_unit", option="cm")
    assert bed.writes == ["0000aa1081000055"]


@pytest.mark.parametrize(
    ("command", "seconds", "reply", "frame"),
    (
        ("save", 1.5, "aa7f", "0000aa1061000055"),
        ("units", 6.0, "aa0a041502", "0000aa1082000055"),
    ),
)
async def test_queued_desk_command_gets_its_own_reply_window(
    hass, mock_bleak_client, command, seconds, reply, frame
):
    bed = await _office_setup(hass, mock_bleak_client, "dot_desk", "BLE#100")
    submitted = asyncio.Event()
    mock_bleak_client.write_gatt_char.side_effect = lambda *_args, **_kwargs: submitted.set()
    rx = app.DESK_GATT[2]

    with virtual_clock():
        async with bed.coordinator.controller._ble_lock:
            task = asyncio.create_task(
                bed.action("save_preset", preset=1)
                if command == "save"
                else bed.call("select", "select_option", "smartoffice_desk_unit", option="inch")
            )
            await asyncio.sleep(seconds + 0.2)
            bed.notify(rx, bytes.fromhex(reply))
            assert not bed.writes
        await asyncio.wait_for(submitted.wait(), 1)
        await asyncio.sleep(0.1)
        assert not task.done()
        bed.notify(rx, bytes.fromhex(reply))
        assert await task == [frame]


async def test_queued_tv_toggle_compares_with_mode_at_submission(hass, mock_bleak_client):
    bed = await _office_setup(hass, mock_bleak_client, "dot_tv", "DotTV100")
    await _button_entity(bed, "smartoffice_toggle_mode")
    assert bed.coordinator.controller_state["smartoffice_tv_mode"] == "manual"

    with virtual_clock():
        async with bed.coordinator.controller._ble_lock:
            toggle = asyncio.create_task(_press(bed, "smartoffice_toggle_mode"))
            await asyncio.sleep(0.3)
            # The preceding command's Auto report arrives while the new one is queued.
            bed.bed.tv_mode = 1
            bed.notify(app.UART_GATT[2], bytes.fromhex("aea700ff0002020100"))
            assert bed.coordinator.controller_state["smartoffice_tv_mode"] == "auto"
        assert await toggle == ["aea704140018bcb7"] * 6 + [_TV_STOP] * 2
    assert bed.coordinator.controller_state["smartoffice_tv_mode"] == "manual"


async def test_cb37_disconnect_cancels_pending_retry_before_reconnect(
    hass,
    mock_bleak_client,
    mock_bluetooth_service_info,
    monkeypatch,
):
    info = _name(mock_bluetooth_service_info, "SMARTBED7123")
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.smartoffice.bluetooth.async_last_service_info",
        lambda *_args, **_kwargs: info,
    )
    monkeypatch.setattr(app, "CB37_CONFIG_RETRY_SECONDS", 1.0)
    receiver = SmartOffice("shared", app.UART_GATT[1], app.UART_GATT[2], "cb37", b"")
    bed = await Setup(
        hass,
        mock_bleak_client,
        receiver,
        "smartoffice:shared:smartbed7123",
        {
            "bed_type": "smartoffice",
            CONF_PROTOCOL_VARIANT: "shared",
            CONF_BLE_DEVICE_NAME: ADDRESS,
        },
    ).start()
    first = bed.coordinator.controller
    timer = first._retry_task
    assert timer is not None and not timer.done()
    old_char, old_callback = bed.callbacks[app.UART_GATT[2]]
    assert await bed.coordinator.async_disconnect()
    await asyncio.gather(timer, return_exceptions=True)
    assert timer.cancelled()
    mock_bleak_client.write_gatt_char.reset_mock()
    assert await bed.coordinator.async_connect()
    new = bed.coordinator.controller
    retry = new._retry_task
    assert retry is not None and retry is not timer
    old_callback(old_char, bytearray.fromhex("2a00000581038001000000000000000000000000"))
    await asyncio.wait_for(asyncio.shield(retry), 2)
    await asyncio.sleep(0.25)
    assert bed.writes.count("2a000005810901ffff00002225124b") == 2
    assert "2a000005810980ffff00002225124b" not in bed.writes


def test_smartoffice_entries_are_never_pair_candidates(hass):
    entries = []
    for index in (1, 2):
        entry = MockConfigEntry(
            domain="adjustable_bed",
            state=ConfigEntryState.LOADED,
            data={
                "address": f"AA:BB:CC:DD:EE:0{index}",
                "bed_type": "smartoffice",
                "protocol_variant": "topsky",
            },
        )
        entry.add_to_hass(hass)
        entries.append(entry)
    assert active_pairing_candidates(hass) == []
    with pytest.raises(ValueError, match="OKIN SmartOffice supports standalone entries only"):
        build_pair_entry_data(entries[0].data, entries[1].data, name="Two mounts")


@pytest.mark.parametrize(
    ("button", "disconnect_after"), ((True, 2), (False, 2), (False, 3), (True, 4))
)
async def test_recall_needs_the_complete_release_on_its_original_link(
    hass,
    mock_bleak_client,
    button,
    disconnect_after,
):
    bed = await _office_setup(hass, mock_bleak_client, "topsky", "TopSkyTV100")
    original = mock_bleak_client.write_gatt_char.side_effect

    def drop():
        mock_bleak_client.is_connected = False
        bed.coordinator._on_disconnect(mock_bleak_client)

    async def write(char, data, **kwargs):
        await original(char, data, **kwargs)
        if mock_bleak_client.write_gatt_char.await_count == disconnect_after:
            asyncio.get_running_loop().call_later(0.025, drop)

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock():
        action = _press(bed, "preset_memory_1") if button else bed.action("goto_preset", preset=1)
        if disconnect_after < 4:
            with pytest.raises(BedNotConnectedError):
                await action
        else:
            await action
        await asyncio.sleep(0.05)
    assert bed.writes == ([_TV_RECALL] * 2 + [_TV_STOP] * 2)[:disconnect_after]
    assert not bed.coordinator.is_connected
    assert await bed.coordinator.async_connect()
    assert len(bed.writes) == disconnect_after


@pytest.mark.parametrize("status", (3, 4))
@pytest.mark.parametrize("repeat_fault", (False, True))
async def test_first_calibration_fault_stops_without_a_calibration_release(
    hass,
    mock_bleak_client,
    status,
    repeat_fault,
):
    bed = await _office_setup(hass, mock_bleak_client, "topsky", "TopSkyTV100")
    await _button_entity(bed, "smartoffice_calibrate")
    fault = bytes((0xAE, 0xA7, 0, 0xFF, status, 2, 2, 0, 1))

    async def write(_char, data, **_kwargs):
        assert data.hex() == _TV_CALIBRATE
        bed.notify(app.UART_GATT[2], fault)

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock():
        if repeat_fault:
            bed.notify(app.UART_GATT[2], fault)
        with pytest.raises(ServiceValidationError, match="fault during calibration"):
            await _press(bed, "smartoffice_calibrate", confirmed=True)
    assert bed.writes == [_TV_CALIBRATE]


@pytest.mark.parametrize("retry_fails", (False, True))
@pytest.mark.parametrize(("previous", "releases"), (("move", 3), ("recall", 2)))
async def test_calibration_retries_the_previous_release_before_starting(
    hass,
    mock_bleak_client,
    previous,
    releases,
    retry_fails,
):
    bed = await _office_setup(hass, mock_bleak_client, "topsky", "TopSkyTV100")
    await _button_entity(bed, "smartoffice_calibrate")
    original = mock_bleak_client.write_gatt_char.side_effect
    fail_stop = True

    async def write(char, data, **kwargs):
        if fail_stop and data.hex() == _TV_STOP:
            raise BleakError("simulated failed release")
        await original(char, data, **kwargs)

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock():
        with pytest.raises(HomeAssistantError, match="simulated failed release"):
            if previous == "move":
                await bed.call("cover", "open_cover", "smartoffice_tilt")
            else:
                await bed.action("goto_preset", preset=1)
        assert bed.writes[-releases:] == [_TV_STOP] * releases
        fail_stop = retry_fails
        if retry_fails:
            with pytest.raises(HomeAssistantError, match="simulated failed release"):
                await _press(bed, "smartoffice_calibrate", confirmed=True)
            assert bed.writes == [_TV_STOP] * releases
        else:
            assert await _press(bed, "smartoffice_calibrate", confirmed=True) == (
                [_TV_STOP] * releases + [_TV_CALIBRATE] * 3 + [_TV_CALIBRATION_STOP]
            )


async def test_stop_before_calibration_write_uses_the_ordinary_stop(hass, mock_bleak_client):
    bed = await _office_setup(hass, mock_bleak_client, "topsky", "TopSkyTV100")
    await _button_entity(bed, "smartoffice_calibrate")
    with virtual_clock():
        calibration = asyncio.create_task(_press(bed, "smartoffice_calibrate", confirmed=True))
        await asyncio.sleep(0.05)
        assert not bed.writes
        assert await bed.action("stop_all") == [_TV_STOP] * 3
        await calibration


@pytest.mark.parametrize(
    ("advertised", "effective", "target", "accepted"),
    (
        ("SMARTBED7123", "STAR254205", "STAR254205", False),
        ("SMARTBED7123", "SMARTBED7123", "STAR254205", False),
        ("STAR25", "STAR254205", "STAR254205", False),
        ("SMARTBED7123", "STAR254205", ADDRESS, True),
        ("SMARTBED7123", "STAR254205", "SMARTBED7123", True),
    ),
)
async def test_shared_runtime_binds_to_the_live_packet_name(
    hass,
    mock_bleak_client,
    mock_bluetooth_service_info,
    advertised,
    effective,
    target,
    accepted,
):
    info = _name(mock_bluetooth_service_info, effective)
    info.device.name = "STAR254205"
    info.raw = bytes((len(advertised) + 1, 9)) + advertised.encode("ascii")
    sid = "smartoffice:shared:smartbed7123"
    bed = Setup(
        hass,
        mock_bleak_client,
        SmartOffice("shared", *app.UART_GATT[1:], "cb37", b""),
        sid,
        {"bed_type": "smartoffice", CONF_PROTOCOL_VARIANT: "shared", CONF_BLE_DEVICE_NAME: target},
    )
    bed.entry.add_to_hass(hass)
    with patch(
        "custom_components.adjustable_bed.beds.smartoffice.bluetooth.async_last_service_info",
        return_value=info,
    ):
        assert await hass.config_entries.async_setup(bed.entry.entry_id) is accepted
    if accepted:
        assert bed.writes[0] == "2a000005810901ffff00002225124b"
    else:
        mock_bleak_client.start_notify.assert_not_awaited()
        mock_bleak_client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("variant", "name", "control", "stop"),
    (
        ("dot_desk", "BLE#100", "height_up", ["0000aa1040000055"]),
        ("dot_tv", "DotTV100", "tilt_up", [_TV_STOP] * 3),
    ),
)
async def test_minimum_hold_without_a_motion_frame_reports_failure(
    hass,
    mock_bleak_client,
    variant,
    name,
    control,
    stop,
):
    bed = await _office_setup(hass, mock_bleak_client, variant, name)
    with virtual_clock(), pytest.raises(BedCommandTimedOutError):
        await bed.action("hold_control", control=control, duration=0.1)
    assert bed.writes == stop


async def test_all_busy_ticks_leave_a_tap_unconfirmed(hass, mock_bleak_client):
    bed = await _office_setup(hass, mock_bleak_client, "topsky", "TopSkyTV100")
    with virtual_clock():
        async with bed.coordinator.controller._ble_lock:
            movement = asyncio.create_task(bed.call("cover", "open_cover", "smartoffice_tilt"))
            await asyncio.sleep(0.47)
            assert not bed.writes
        with pytest.raises(BedCommandTimedOutError):
            await movement
    assert bed.writes == [_TV_STOP] * 3


async def test_retrying_a_failed_release_can_consume_a_tap(hass, mock_bleak_client):
    bed = await _office_setup(hass, mock_bleak_client, "topsky", "TopSkyTV100")
    original = mock_bleak_client.write_gatt_char.side_effect
    fail_stop = True

    async def write(char, data, **kwargs):
        if fail_stop and data.hex() == _TV_STOP:
            raise BleakError("simulated failed release")
        await original(char, data, **kwargs)

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock():
        with pytest.raises(HomeAssistantError, match="simulated failed release"):
            await bed.call("cover", "open_cover", "smartoffice_tilt")
        fail_stop = False
        with pytest.raises(BedCommandTimedOutError):
            await bed.call("cover", "close_cover", "smartoffice_tilt")
    assert bed.writes == [_TV_STOP] * 6
