"""Flexsteel Pulse vectors, setup and the controls built by HA's entity platforms."""

import asyncio
import json
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.data_entry_flow import FlowResultType

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.codec import okin_5a, okin_cb37
from custom_components.adjustable_bed.codec import okin_seating as codec
from custom_components.adjustable_bed.profiles import flexsteel_pulse as app
from scripts.wire_snapshot import FakeServices
from tests.entity_sends import entity_sends, scenario
from tests.form_helpers import form_answers, past_fitting_apps, select_options
from tests.test_config_flow import _PatchGate

FIXTURES = Path(__file__).parent / "fixtures" / "flexsteel_pulse"
ADDRESS = "AA:BB:CC:DD:EE:FF"
FAMILY = const.BED_TYPE_FLEXSTEEL_PULSE

NAMES = {
    "audio": "FLX_AUDIO",
    "rush": "flx_Rush",
    "sofa_okin": "SOFA-OKIN-FLX",
    "ashley": "AS_BLE_P2-FLX",
    "ashley_s": "AS_BLE_S3-FLX",
    "dot_sonic": "OKIN-SF06-CTRL-FLX",
    "dot_air": "OKIN-FLX",
    "yoga_5": "YOGA_5-FLX",
    "yoga": "YOGA-FLX",
    "kuka": "KUKA-FLX",
    "dot_00": "DOT_BLE_00-FLX",
    "dot_01": "DOT_BLE_01-FLX",
    "dot_02": "DOT_BLE_02-FLX",
    "dot_03": "DOT_BLE_03-FLX",
    "palliser": "PALLISER-FLX",
    "cb37": "SMARTBED7FLX",
    "elevate": "ELEVATEFLX",
    "cb2420": "SMARTBED0FLX",
    "cb1221": "SMARTBED1FLX",
    "cb1221_light": "SMARTBED0FLX",
    "cb2422": "SMARTBED2FLX",
    "cb2442": "SMARTBED4FLX",
    "cb2454": "SMARTBED5FLX",
    "cb2420_open": "SMARTBED8FLX",
    "cb25_star": "STAR25FLX",
    "cb254202": "STAR254202FLX",
    "cb254206": "STAR254206FLX",
    "cb254257": "STAR254257FLX",
    "f23": "STAR254205FLX",
    "kneading": "STAR255402FLX",
    "desk_bt": "DESK_BT_FLX",
    "dot_desk": "BLE#FLX",
    "topsky": "TOPSKYTVFLX",
    "topsky_73p": "TOPSKY-73PFLX",
    "dot_tv": "DOTTVFLX",
}


def vectors(name):
    return [
        pytest.param(row, id=row["id"])
        for line in (FIXTURES / name).read_text().splitlines()
        if (row := json.loads(line))
    ]


@pytest.mark.parametrize("row", vectors("wire.jsonl"))
def test_frozen_wire_frames(row):
    values = row["inputs"]
    match row["protocol"]:
        case "P1" | "P3":
            result = codec.frame(
                values["address"],
                values["group"],
                values["opcode"],
                values["mode"],
                bytes(values["payload"]),
            )
        case "P2":
            result = (
                codec.LEGACY_QUERY
                if values["key"] is None
                else codec.legacy(values["key"], values["command_type"])
            )
        case "P4":
            match values["operation"]:
                case "clock":
                    year, *fields, zone = values["clock"]
                    result = okin_cb37.clock((year - 2000, *fields), zone)
                case "config":
                    result = okin_cb37.configuration(values["page_mask"].bit_length())
                case "version":
                    result = okin_cb37.QUERY_SOFTWARE
                case _:
                    raise AssertionError(values["operation"])
        case "P5":
            result = okin_5a.request(0x0B)
        case _:
            raise AssertionError(row["protocol"])
    assert result == bytes.fromhex(row["expected_bytes"])


@pytest.mark.parametrize("row", vectors("reports.jsonl"))
def test_frozen_notifications(row):
    data = bytes.fromhex(row["input_hex"])
    expected = row["expected"]
    match row["parser"]:
        case "countdown":
            decoded = codec.countdown(data, air=row["subtype"] == "air")
            actual = (
                {k: v for k, v in asdict(decoded).items() if v is not None} if decoded else None
            )
        case "version_full":
            address = row.get("address", 1)
            if address not in (1, 2):
                actual = None
            else:
                version = next(codec.versions(codec.Report(address, 1, 0x16, 3, data)), None)
                actual = (
                    {k: v for k, v in asdict(version).items() if k != "address"}
                    if version
                    else None
                )
        case "response" | "lock":
            wanted = row.get("group", 1)
            record = next(
                (r for r in codec.reports(data) if r.opcode == 1 and r.group == wanted),
                None,
            )
            if record is None:
                actual = None
            elif row["parser"] == "lock":
                actual = {"address": record.address, "locked": record.payload[0] == 1}
            else:
                actual = [record.address, record.payload.hex(" ")]
        case "version_packet":
            actual = [
                {k: v for k, v in asdict(version).items() if v is not None or k == "address"}
                for report in codec.reports(data)
                for version in codec.versions(report)
            ]
        case "flex_sonic":
            parsed = codec.sonic(data, resolved=row.get("resolved", True), elapsed_ms=row["age_ms"])
            state = parsed.state
            actual = {
                "online": parsed.online,
                "cache": list(parsed.cache)
                if parsed.cache is not None and row["current_side"]
                else None,
                "state": None
                if state is None
                else {
                    "intensity": list(state.intensities),
                    "volume": state.volume,
                    "bass": state.bass,
                    "treble": state.treble,
                    "mode": state.mode,
                },
            }
        case "cb37_software":
            dispatched = len(data) >= 19 and data[3:5] == b"\x05\x82"
            actual = {"dispatch": dispatched, "version": okin_cb37.software_version(data)}
        case _:
            raise AssertionError(row["parser"])
    assert actual == expected


@pytest.mark.parametrize("row", vectors("gestures.jsonl"))
def test_app_memory_release_against_sender_queue(row):
    """The app's press/release timing explains why HA saves are separate actions."""
    ticks, slot, model = (row["inputs"][name] for name in ("elapsed_ticks", "slot", "profile"))
    released, dequeued = row["inputs"]["release"], row["inputs"].get("dequeued", 0)
    saves = ticks >= app.SAVE_TICKS
    if model == "flex":
        events = ([f"flex:save:{slot}"] if saves else []) + (
            [f"flex:recall:{slot}"] if released else []
        )
    else:
        repeats = slot in ((0, 1) if model == "dot" else (1, 2))
        pending = []
        if saves and model == "palliser":
            pending.append("program")
        if saves and repeats:
            pending.append("save")
        events = [*pending[:dequeued], "recall-repeat"] if released and repeats else pending
    assert events == row["expected"]


@pytest.mark.parametrize("suffix", ("7FLX", "94", "e4", "a2", "b1", "c2", "d4", "D6"))
def test_cb37_accepts_proven_series(suffix):
    assert app.cb37_series(f"SMARTBED{suffix}")


@pytest.mark.parametrize("suffix", ("7404", "7405", "9", "e", "a", "b", "c3", "d5"))
def test_cb37_rejects_other_series(suffix):
    assert not app.cb37_series(f"SMARTBED{suffix}")


def test_selector_gate():
    assert app.identify("FLX_SOMETHING", {}) is None
    assert app.identify("SMARTBED7404FLX", {}) is None
    assert app.identify("SOFA-OKIN", {}) is None
    assert app.identify("OKIN-FLX", {179: b"\xa6\xa8", 178: b"\xa6\x00\xa8"}) is None
    assert app.identify("OKIN-FLX", {178: b"\xff\xa6\xa8\x00"}) is app.MODELS["dot_air"]
    assert app.identify("CON_NET_BT_FLX", {}) is None
    assert app.identify("TOPSKYTV", {}) is None


@pytest.mark.parametrize(
    ("name", "manufacturer", "expected"),
    (
        ("SMARTBED7FLX", {12: b"DOT\x00\x04"}, "cb37"),
        ("SMARTBED7404FLX", {3: b"DOT\x00\x13", 12: b"\xffDOT\x00\x31"}, "cb1221_light"),
        ("SMARTBED5FLX", {1: b"DOT\x00\x13DOT\x00\x02DOT\x00\x00"}, "cb2422"),
        ("SMARTBED5FLX", {1: b"DOT\x00\x13"}, "cb2454"),
        ("star254201flx", {}, "cb254202"),
        ("star254203flx", {}, "f23"),
        ("star255401flx", {}, "f23"),
        ("star255403flx", {}, "kneading"),
    ),
)
def test_classifier_order_and_aliases(name, manufacturer, expected):
    assert app.identify(name, manufacturer) is app.MODELS[expected]


@pytest.mark.parametrize("model", NAMES)
async def test_discovery_and_setup_pick_each_receiver(
    hass,
    enable_custom_integrations,
    mock_bluetooth_service_info,
    model,
):
    chosen = app.MODELS[model]
    name = NAMES[model]
    info = mock_bluetooth_service_info
    info.name = info.device.name = info.advertisement.local_name = name
    info.address = info.device.address = ADDRESS
    info.service_uuids = [chosen.gatt[0]]
    info.manufacturer_data = {
        "dot_air": {178: b"\xa6\xa8"},
        "cb1221_light": {13: b"DOT\x00\x31"},
    }.get(model, {})
    service, write, notify = chosen.gatt
    services = {"services": {service: [write, notify]},
                "properties": {write: ["write-without-response"], notify: ["notify"]}}
    if chosen.device_info:
        revision = const.DEVICE_INFO_CHARS["software_revision"]
        services["services"][const.DEVICE_INFO_SERVICE_UUID] = [revision]
        services["properties"][revision] = ["read"]
    client = SimpleNamespace(
        address=ADDRESS,
        is_connected=True,
        services=FakeServices(services),
        disconnect=AsyncMock(),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        read_gatt_char=AsyncMock(return_value=bytearray(b"175")),
        write_gatt_char=AsyncMock(),
    )
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    flow = hass.config_entries.flow
    with (
        _PatchGate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await flow.async_init(
            const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
        )
        if chosen.wire in (app.Wire.DESK, app.Wire.TV):
            assert result["step_id"] == "bluetooth_disambiguate"
            assert set(select_options(result, "bed_type_choice")) == {
                const.BED_TYPE_SMARTOFFICE, FAMILY, "show_all",
            }
            result = await flow.async_configure(result["flow_id"], {"bed_type_choice": FAMILY})
        forms = []
        for _ in range(12):
            if result["type"] is FlowResultType.CREATE_ENTRY:
                break
            if result["type"] is FlowResultType.SHOW_PROGRESS:
                await hass.async_block_till_done()
                result = await flow.async_configure(result["flow_id"])
            else:
                answers = form_answers(result)
                forms.append((result["step_id"], answers))
                result = await flow.async_configure(result["flow_id"], answers)
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    assert result["data"][const.CONF_BED_TYPE] == FAMILY
    assert result["data"][const.CONF_PROTOCOL_VARIANT] == model, forms


@pytest.mark.parametrize("model", NAMES)
async def test_real_platform_controls_and_modes(model):
    def relevant(domain, entity):
        key = getattr(getattr(entity, "entity_description", None), "key", None) or entity._spec.key
        return (
            domain in ("cover", "media_player", "switch", "select")
            or (domain == "button" and (key.startswith(("flexsteel_", "preset_"))))
            or (domain == "number" and any(token in key for token in ("sonic", "bass", "treble")))
        )

    drive = await entity_sends(scenario(f"{FAMILY}:{model}"), only=relevant)
    assert not drive.failures
    writes = {send.payload.hex() for send in drive.sends if send.source != "connect"}
    if not app.MODELS[model].motors and model != "dot_sonic":
        assert not writes
    elif model == "dot_sonic":
        assert "a55aec01000c1203" in writes
        assert all(send.char == app.DOT_SONIC[1] for send in drive.sends)
    elif model == "palliser":
        assert {"05020000000100", "05020000100000", "05022000000200"} <= writes
    elif model.startswith("dot_0"):
        assert {"05020000000400", "05020000000000"} <= writes
        assert ("05020000200001" in writes) == (model != "dot_00")
    else:
        assert {"a55aaf0100020102", "a55aae010002f002"} <= writes
        if model == "rush":
            assert any(packet[10:14] == "0d02" for packet in writes)


def test_ashley_name_and_version_motor_limits():
    assert app.ashley_motors("ashley", "AS_BLE_P2-FLX") == 2
    assert app.ashley_motors("ashley_s", "as_ble_s3.FLX") == 3
    assert app.ashley_motors("ashley_s", "AS_BLE_S33-FLX") is None
    assert app.ashley_motors("cb37", "AS_BLE_S2-FLX") is None
    assert app.ashley_hardware_motors("REV CB.03.10") == 1
    assert app.ashley_hardware_motors("CB.03.20") == 2
    assert app.ashley_hardware_motors("cb.03.30A") == 3
    assert app.ashley_hardware_motors("CB.13.10") is None


@pytest.mark.parametrize("receiver", ("cb37", "elevate", "dot_sonic", "audio"))
async def test_reconfigure_uses_selected_receivers_motor_controls(
    hass, enable_custom_integrations, receiver, connected_bed
):
    from homeassistant.const import CONF_ADDRESS, CONF_NAME
    from homeassistant.exceptions import HomeAssistantError
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.profile_migration import reconfigure_context
    from tests.test_vmatbasic_public import invoke

    entry = MockConfigEntry(
        domain=const.DOMAIN,
        unique_id=ADDRESS,
        data={
            CONF_ADDRESS: ADDRESS,
            CONF_NAME: "Pulse furniture",
            const.CONF_BED_TYPE: FAMILY,
            const.CONF_PROTOCOL_VARIANT: "ashley_s",
            const.CONF_BLE_DEVICE_NAME: NAMES["ashley_s"],
            const.CONF_PRODUCT_TYPE: "sofa",
            "capabilities": {FAMILY: {"motors": 2}},
        },
    )
    entry.add_to_hass(hass)
    manager = hass.config_entries.flow
    result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))
    result = await past_fitting_apps(hass, result)
    assert result["step_id"] == "reconfigure_bed_type"
    flow_id = result["flow_id"]
    result = await manager.async_configure(flow_id, {const.CONF_BED_TYPE: FAMILY})
    assert result["step_id"] == "profile_questions"
    answers = {const.CONF_PROTOCOL_VARIANT: receiver}
    if receiver == "audio":
        answers[const.CONF_PRODUCT_TYPE] = "sofa"
    result = await manager.async_configure(flow_id, answers)
    assert result["step_id"] == "migration_confirm"
    result = await manager.async_configure(flow_id, {"action": "apply"})
    assert result["reason"] == "migration_applied"
    assert entry.data[const.CONF_PROTOCOL_VARIANT] == receiver

    bed, client = await connected_bed(receiver, entry=entry)
    if receiver == "audio":
        assert "lumbar_out" in bed.controller.held_control_options
    else:
        assert not bed.controller.held_control_options
        assert not bed.controller.motor_control_specs
        with pytest.raises(HomeAssistantError):
            await invoke(
                hass, [(bed, const.SIDE_BOTH)], "hold_control", control="recline_out", duration=0.1
            )
        client.write_gatt_char.assert_not_awaited()


@pytest.fixture
async def connected_bed(hass):
    from homeassistant.const import CONF_ADDRESS, CONF_NAME
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.controller_factory import create_controller
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
    from tests.test_vmatbasic_public import close

    beds = []

    async def connect(model, coordinator=None, *, product_type="single", entry=None):
        app_model = app.MODELS[model]
        service, write, notify = app_model.gatt
        services = {
            "services": {service: [write, notify]},
            "properties": {write: ["write-without-response"], notify: ["notify"]},
        }
        if app_model.device_info:
            revision = const.DEVICE_INFO_CHARS["software_revision"]
            services["services"][const.DEVICE_INFO_SERVICE_UUID] = [revision]
            services["properties"][revision] = ["read"]
        client = SimpleNamespace(
            address=ADDRESS,
            is_connected=True,
            start_notify=AsyncMock(),
            stop_notify=AsyncMock(),
            write_gatt_char=AsyncMock(),
            disconnect=AsyncMock(),
            read_gatt_char=AsyncMock(return_value=bytearray(b"175")),
            services=FakeServices(services),
        )
        if coordinator is None:
            if entry is None:
                entry = MockConfigEntry(
                    domain=const.DOMAIN,
                    data={
                        CONF_ADDRESS: ADDRESS,
                        CONF_NAME: "Pulse furniture",
                        const.CONF_BED_TYPE: FAMILY,
                        const.CONF_PROTOCOL_VARIANT: model,
                        const.CONF_PRODUCT_TYPE: product_type,
                        const.CONF_DISABLE_ANGLE_SENSING: True,
                    },
                )
                entry.add_to_hass(hass)
            coordinator = AdjustableBedCoordinator(hass, entry)
            beds.append(coordinator)
        else:
            coordinator.client.is_connected = False
            coordinator.controller.on_disconnect()
        coordinator._client = client
        controller = coordinator._controller = await create_controller(
            coordinator, FAMILY, model, client, NAMES[model]
        )
        await coordinator._async_restore_app_state(controller)
        await controller.async_on_connect(
            SimpleNamespace(
                client=client,
                persist_capability_snapshot=lambda **_kwargs: None,
            )
        )
        coordinator._link_ready = True
        client.write_gatt_char.reset_mock()
        return coordinator, client

    yield connect
    for coordinator in beds:
        coordinator.controller.on_disconnect()
        await close(coordinator)


@pytest.mark.parametrize(
    ("model", "slot", "frames"),
    (
        ("dot_01", 1, ["05020000200001"]),
        ("palliser", 2, ["05020000100000", "05020000200000"]),
        ("palliser", 3, ["05020000100000", "05020000400000"]),
        ("audio", 1, ["a55a39010102120200"]),
    ),
)
async def test_save_action_requires_confirmation_and_never_installs_a_recall(
    hass,
    connected_bed,
    model,
    slot,
    frames,
):
    from homeassistant.exceptions import ServiceValidationError

    from tests.test_vmatbasic_public import invoke

    bed, client = await connected_bed(model)
    targets = [(bed, const.SIDE_BOTH)]
    with pytest.raises(ServiceValidationError, match="(?i)confirm"):
        await invoke(hass, targets, "save_preset", preset=slot)
    client.write_gatt_char.assert_not_awaited()
    await invoke(hass, targets, "save_preset", preset=slot, confirmed=True)
    result = [call.args[1].hex() for call in client.write_gatt_char.await_args_list]
    assert result == frames


@pytest.mark.parametrize("slot", [1, 4])
async def test_palliser_unsupported_save_cannot_arm_the_receiver(hass, connected_bed, slot):
    from homeassistant.exceptions import ServiceValidationError

    from tests.test_vmatbasic_public import invoke

    bed, client = await connected_bed("palliser")
    assert f"flexsteel_save_{slot}" not in {
        spec.key for spec in bed.controller.controller_button_specs
    }
    with pytest.raises(ServiceValidationError, match="Memory"):
        await invoke(hass, [(bed, const.SIDE_BOTH)], "save_preset", preset=slot, confirmed=True)
    client.write_gatt_char.assert_not_awaited()


async def test_interrupted_palliser_save_blocks_recall_on_replacement_link(hass, connected_bed):
    from homeassistant.exceptions import HomeAssistantError

    from tests.test_vmatbasic_public import invoke

    bed, client = await connected_bed("palliser")
    targets = [(bed, const.SIDE_BOTH)]

    def interrupt(_char, data, **_options):
        if data.hex() == "05020000100000":
            bed.cancel_command.set()

    client.write_gatt_char.side_effect = interrupt
    await invoke(hass, targets, "save_preset", preset=2, confirmed=True)
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
        "05020000100000"
    ]
    _, replacement = await connected_bed("palliser", bed)
    with pytest.raises(HomeAssistantError, match="interrupted"):
        await invoke(hass, targets, "goto_preset", preset=2)
    replacement.write_gatt_char.assert_not_awaited()

    await invoke(hass, targets, "save_preset", preset=3, confirmed=True)
    assert [call.args[1].hex() for call in replacement.write_gatt_char.await_args_list] == [
        "05020000100000",
        "05020000400000",
    ]
    replacement.write_gatt_char.reset_mock()
    await invoke(hass, targets, "goto_preset", preset=2)
    assert replacement.write_gatt_char.await_args_list[0].args[1].hex() == "05020000200000"


@pytest.mark.parametrize(
    ("wall_clock", "expected"),
    (
        ((2026, 12, 29, 4, 26, 40, 60), "aa00000301081a0c1d02041a2801"),
        ((2026, 12, 27, 23, 59, 58, -330), "aa00000301081a0c1b07173b3afb"),
    ),
)
async def test_cb37_sync_clock_action_uses_local_wall_time(
    hass,
    connected_bed,
    wall_clock,
    expected,
):
    from datetime import datetime, timedelta, timezone

    from tests.test_vmatbasic_public import invoke

    bed, client = await connected_bed("cb37")
    *fields, offset = wall_clock
    instant = datetime(*fields, tzinfo=timezone(timedelta(minutes=offset)))
    with patch("homeassistant.util.dt.now", return_value=instant):
        await invoke(hass, [(bed, const.SIDE_BOTH)], "sync_clock")
    sent = client.write_gatt_char.await_args
    assert sent.args[1].hex() == expected
    assert sent.kwargs["response"] is False


@pytest.mark.parametrize("model", ["audio", "dot_sonic"])
async def test_online_is_published_before_rejecting_an_invalid_bluetooth_enum(connected_bed, model):
    from custom_components.adjustable_bed.beds.flexsteel_pulse.accessories import (
        SONIC_ONLINE,
        VOLUME,
    )

    bed, client = await connected_bed(model)
    receive = client.start_notify.await_args.args[1]
    reply = bytearray.fromhex("a55a0001130c0101010303000101200000000000ff0002fe32aaff")
    receive(None, reply)
    assert bed.controller_state.get(SONIC_ONLINE) is True
    assert bed.controller_state.get(VOLUME) is None
    reply[9] = 2
    receive(None, reply)
    assert bed.controller_state.get(VOLUME) == 16


async def test_confirmed_sonic_off_releases_home_wait(hass, connected_bed):
    from custom_components.adjustable_bed.beds.flexsteel_pulse.accessories import SONIC_POWER
    from custom_components.adjustable_bed.switch import AdjustableBedControllerSwitch
    from tests.test_vmatbasic_public import invoke

    bed, client = await connected_bed("audio")
    receive = client.start_notify.await_args.args[1]
    report = bytearray.fromhex("a55a0001130c010300020100000108000000003232000232320000")
    receive(None, report)
    assert bed.controller_state.get(SONIC_POWER) is False
    spec = next(
        spec for spec in bed.controller.controller_switch_specs if spec.key == "sonic_massage"
    )
    await AdjustableBedControllerSwitch(bed, spec).async_turn_on()
    assert bed.controller_state.get(SONIC_POWER) is True

    off_sent = asyncio.Event()

    def commanded_off(state):
        if state.get(SONIC_POWER) is False:
            off_sent.set()

    unregister = bed.register_controller_state_callback(commanded_off)
    try:
        async with asyncio.TaskGroup() as tasks:
            home = tasks.create_task(
                invoke(hass, [(bed, const.SIDE_BOTH)], "hold_control", control="home", duration=0.1)
            )
            await asyncio.wait_for(off_sent.wait(), 0.5)
            assert client.write_gatt_char.await_args.args[1][5:7] == b"\x0c\x07"
            # Exercise an accepted OFF report independently of the wire echo window.
            with patch.object(bed.controller, "_sonic_writes", {}):
                receive(None, report)
            await asyncio.wait_for(home, 0.5)
    finally:
        unregister()
    assert b"\x02\x09" in [call.args[1][5:7] for call in client.write_gatt_char.await_args_list]


async def test_stop_retries_failed_held_release_alongside_other_seat_recall(hass, connected_bed):
    from bleak.exc import BleakError
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.adjustable_bed.select import AdjustableBedControllerSelect
    from custom_components.adjustable_bed.services import async_register_services
    from tests.test_vmatbasic_public import invoke

    bed, client = await connected_bed("audio", product_type="sofa")
    seat = AdjustableBedControllerSelect(
        bed, next(spec for spec in bed.controller.controller_select_specs if spec.key == "seat_side")
    )
    target = [(bed, const.SIDE_BOTH)]
    await seat.async_select_option("right")
    await invoke(hass, target, "goto_preset", preset=1)
    await seat.async_select_option("left")
    client.write_gatt_char.reset_mock()

    started = asyncio.Event()
    stops = []

    def first_left_stop_fails(_char, data, **_options):
        if data.hex() == "a55aaf0100020102":
            started.set()
        if data[5:7] == b"\x02\xf0":
            stops.append(data.hex())
            if len(stops) == 1:
                assert stops[0] == "a55aae010002f002"
                raise BleakError("First left release failed")

    client.write_gatt_char.side_effect = first_left_stop_fails
    await async_register_services(hass)
    with patch(
        "custom_components.adjustable_bed.services._resolve_sided_targets", return_value=(target, [])
    ):
        movement = asyncio.create_task(
            hass.services.async_call(
                const.DOMAIN, "hold_control",
                {"device_id": "selected", "control": "recline_out", "duration": 1}, blocking=True,
            )
        )
        try:
            await asyncio.wait_for(started.wait(), 0.5)
            await hass.services.async_call(
                const.DOMAIN, "stop_all", {"device_id": "selected"}, blocking=True
            )
            with pytest.raises(HomeAssistantError):
                await movement
        finally:
            if not movement.done():
                movement.cancel()
            await asyncio.gather(movement, return_exceptions=True)
    assert stops == ["a55aae010002f002", "a55a08020002f002", "a55aae010002f002"]


async def test_kuka_uses_latest_inactive_seat_channels_and_commanded_volume(connected_bed):
    from custom_components.adjustable_bed.media_player import AdjustableBedMediaPlayer
    from custom_components.adjustable_bed.number import AdjustableBedControllerNumber
    from custom_components.adjustable_bed.select import AdjustableBedControllerSelect

    bed, client = await connected_bed("kuka", product_type="sofa")
    selects = {
        spec.key: AdjustableBedControllerSelect(bed, spec)
        for spec in bed.controller.controller_select_specs
    }
    seat = selects["seat_side"]
    receive = client.start_notify.await_args.args[1]
    await seat.async_select_option("right")
    report = bytearray.fromhex("a55a0002130c010300020100000108000000003232000201020000")
    receive(None, report)
    await seat.async_select_option("left")
    report[-4:-2] = b"\x51\x52"
    receive(None, report)
    await seat.async_select_option("right")

    slider = AdjustableBedControllerNumber(
        bed,
        next(
            spec
            for spec in bed.controller.controller_number_specs
            if spec.key == "flexsteel_sonic_channel_1"
        ),
    )
    assert slider.native_value == 81
    await slider.async_set_native_value(33)
    assert client.write_gatt_char.await_args.args[1][5:] == b"\x0c\x1e\x03\x02\x21\x52"

    speaker = AdjustableBedMediaPlayer(bed, bed.controller.controller_media_player_specs[0])
    await speaker.async_set_volume_level(0.75)
    await seat.async_select_option("left")
    await seat.async_select_option("right")
    await selects["flexsteel_playback_mode"].async_select_option("game")
    assert client.write_gatt_char.await_args.args[1][5:] == bytes((12, 35, 3, 2, 12, 50, 100, 2, 100, 100))


async def test_registered_hold_deadline_bounds_submitted_writes(hass, connected_bed):
    from tests.hold_lease_wire import virtual_clock
    from tests.test_vmatbasic_public import invoke

    bed, client = await connected_bed("audio")
    writes = []

    async def slow_receiver(_char, data, **_options):
        if data[5] == 2:
            writes.append((asyncio.get_running_loop().time(), data[6]))
            if data[6] == 1:
                await asyncio.sleep(0.15)

    client.write_gatt_char.side_effect = slow_receiver
    with virtual_clock():
        await invoke(
            hass, [(bed, const.SIDE_BOTH)], "hold_control", control="recline_out", duration=1
        )
    assert [opcode for _, opcode in writes] == [1] * 7 + [0xF0]
    assert writes[-1][0] - writes[0][0] == pytest.approx(1)


@pytest.fixture
async def registered_speaker(
    hass, enable_custom_integrations, mock_coordinator_connected,
    mock_async_ble_device_from_address, mock_establish_connection,
):
    from homeassistant.const import CONF_ADDRESS, CONF_NAME
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant.common import MockConfigEntry

    service, writer, notifier = app.MODELS["audio"].gatt
    clients = []

    async def connect(*_args, disconnected_callback, **_kwargs):
        client = SimpleNamespace(
            address=ADDRESS,
            is_connected=True,
            services=FakeServices({
                "services": {service: [writer, notifier]},
                "properties": {writer: ["write-without-response"], notifier: ["notify"]},
            }),
            start_notify=AsyncMock(), stop_notify=AsyncMock(), write_gatt_char=AsyncMock(),
            disconnect=AsyncMock(), disconnected_callback=disconnected_callback,
        )
        client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
        clients.append(client)
        return client

    mock_establish_connection.side_effect = connect
    device = mock_async_ble_device_from_address.return_value
    device.address, device.name = ADDRESS, NAMES["audio"]
    entry = MockConfigEntry(
        domain=const.DOMAIN, unique_id=ADDRESS, version=5, minor_version=14,
        data={
            CONF_ADDRESS: ADDRESS, CONF_NAME: "Pulse furniture",
            const.CONF_BED_TYPE: FAMILY, const.CONF_PROTOCOL_VARIANT: "audio",
            const.CONF_BLE_DEVICE_NAME: NAMES["audio"], const.CONF_PRODUCT_TYPE: "sofa",
            const.CONF_DISABLE_ANGLE_SENSING: True,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entities = {
        entity.unique_id.removeprefix(f"{ADDRESS}_"): entity.entity_id
        for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }

    async def call(key, operation, **data):
        entity_id = entities[key]
        await hass.services.async_call(
            entity_id.split(".")[0], operation, {"entity_id": entity_id, **data}, blocking=True
        )

    yield entry, clients, entities, call
    await hass.config_entries.async_unload(entry.entry_id)


async def test_registered_cover_reserves_the_ble_lane_through_stop(hass, registered_speaker):
    from custom_components.adjustable_bed.runtime_data import entry_runtime
    from tests.hold_lease_wire import virtual_clock

    entry, clients, _, call = registered_speaker
    client = clients[-1]
    controller = entry_runtime(hass, entry.entry_id).controller
    first_frame = asyncio.Event()
    writes = []
    contender_started = []

    def record_frame(_char, data, **_options):
        if data[5] == 2:
            writes.append((asyncio.get_running_loop().time(), data[6]))
            first_frame.set()

    async def low_level_contender():
        await first_frame.wait()
        async with controller.ble_lock:
            contender_started.append(asyncio.get_running_loop().time())
            await asyncio.sleep(3)

    client.write_gatt_char.side_effect = record_frame
    with virtual_clock():
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(low_level_contender())
            tasks.create_task(call("recline", "open_cover"))
    assert [opcode for _, opcode in writes] == [1] * 20 + [0xF0]
    assert writes[-1][0] - writes[0][0] == pytest.approx(1)
    assert contender_started == [writes[-1][0]]


@pytest.mark.parametrize(
    ("queued_movement", "stop_at"), [(False, 0.25), (True, 0.25), (True, 0.15)]
)
async def test_explicit_stop_reaches_both_seats_before_a_waiting_version_query(
    hass, registered_speaker, queued_movement, stop_at
):
    from homeassistant.helpers import device_registry as dr

    from custom_components.adjustable_bed.runtime_data import entry_runtime
    from tests.hold_lease_wire import virtual_clock

    entry, clients, _, call = registered_speaker
    client = clients[-1]
    controller = entry_runtime(hass, entry.entry_id).controller
    [device] = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    target = {"device_id": device.id}
    first_frame = asyncio.Event()
    right_stop_in_flight = asyncio.Event()
    finish_right_stop = asyncio.Event()
    writes = []
    right_released_at = []

    async def record_frame(_char, data, **_options):
        loop = asyncio.get_running_loop()
        writes.append((loop.time(), data[3], data[5], data[6]))
        if data[5:7] == b"\x02\x01":
            first_frame.set()
        if data[3] == 2 and data[5:7] == b"\x02\xf0":
            if queued_movement:
                right_stop_in_flight.set()
                await finish_right_stop.wait()
            right_released_at.append(loop.time())

    client.write_gatt_char.side_effect = record_frame
    with virtual_clock():
        await call("controller_select_seat_side", "select_option", option="right")
        await hass.services.async_call(const.DOMAIN, "goto_preset", {**target, "preset": 1}, blocking=True)
        await call("controller_select_seat_side", "select_option", option="left")
        writes.clear()
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(call("recline", "open_cover"))
            await first_frame.wait()
            tasks.create_task(controller._query_version(controller._live()))
            await asyncio.sleep(stop_at)
            tasks.create_task(hass.services.async_call(const.DOMAIN, "stop_all", target, blocking=True))
            if queued_movement:
                await asyncio.wait_for(right_stop_in_flight.wait(), 0.1)
                tasks.create_task(call("headrest", "open_cover"))
                await asyncio.sleep(0.075 if stop_at < 0.2 else 0.005)
                finish_right_stop.set()

    releases = [
        (index, at, seat)
        for index, (at, seat, group, opcode) in enumerate(writes)
        if (group, opcode) == (2, 0xF0)
    ]
    assert [seat for _, _, seat in releases] == ([1, 2, 1] if queued_movement else [1, 2])
    assert releases[1][1] - writes[0][0] == pytest.approx(stop_at)
    [(version_index, version_at)] = [
        (index, at)
        for index, (at, _, group, opcode) in enumerate(writes)
        if (group, opcode) == (1, 0x16)
    ]
    assert version_index > releases[1][0]
    assert version_at >= right_released_at[0]
    if queued_movement:
        headrest = [
            index for index, (_, _, group, opcode) in enumerate(writes) if (group, opcode) == (2, 3)
        ]
        assert len(headrest) == 20
        assert version_index < headrest[0] or version_index > releases[2][0]


@pytest.mark.parametrize("end", ["lost_link", "caller_cancelled", "backend_error"])
async def test_version_query_retries_only_preempted_unsent_writes(hass, registered_speaker, end):
    from bleak.exc import BleakError
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.adjustable_bed.runtime_data import entry_runtime
    from tests.hold_lease_wire import virtual_clock

    entry, clients, _, _ = registered_speaker
    old = clients[-1]
    controller = entry_runtime(hass, entry.entry_id).controller
    link = controller._live()
    attempts = []

    def record_version(_char, data, **_options):
        if data[5:7] == b"\x01\x16":
            attempts.append(data)
            raise BleakError("Version request failed")

    old.write_gatt_char.side_effect = record_version
    with virtual_clock():
        version = asyncio.create_task(controller._query_version(link))
        if end == "backend_error":
            with pytest.raises(HomeAssistantError):
                await version
        else:
            await asyncio.sleep(0.1)
            if end == "caller_cancelled":
                version.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await version
            else:
                old.is_connected = False
                old.disconnected_callback(old)
                await version
    assert clients == [old]
    assert len(attempts) == (1 if end == "backend_error" else 0)


async def test_stereo_role_restores_the_delivered_value_for_each_seat(hass, registered_speaker):
    from tests.hold_lease_wire import virtual_clock

    _, clients, entities, call = registered_speaker
    receive = clients[-1].start_notify.await_args.args[1]
    report = bytearray.fromhex("a55a0001130c010300020100000108000000003232000232320000")
    role = "controller_select_flexsteel_stereo_role"
    seat = "controller_select_seat_side"
    with virtual_clock():
        receive(None, report)
        await call(role, "select_option", option="primary")
        await call(seat, "select_option", option="right")
        await call(role, "select_option", option="secondary")
        await call(seat, "select_option", option="left")
        assert hass.states.get(entities[role]).state == "primary"
        await call(seat, "select_option", option="right")
        assert hass.states.get(entities[role]).state == "secondary"
        await asyncio.sleep(2.71)
        report[3] = 2
        receive(None, report)
        assert hass.states.get(entities[role]).state == "primary"


async def test_complete_feedback_during_stereo_write_takes_precedence(hass, registered_speaker):
    from tests.hold_lease_wire import virtual_clock

    _, clients, entities, call = registered_speaker
    client = clients[-1]
    receive = client.start_notify.await_args.args[1]
    report = bytearray.fromhex("a55a0001130c010300020100000108000000003232000232320000")
    role = "controller_select_flexsteel_stereo_role"
    seat = "controller_select_seat_side"
    bass = "controller_number_flexsteel_bass"

    async def reply_while_writing(_char, data, **_options):
        if data[5:7] == b"\x0c\x08":
            await asyncio.sleep(2.71)
            report[10] = 4
            report[19] = 63
            receive(None, report)

    client.write_gatt_char.side_effect = reply_while_writing
    with virtual_clock():
        receive(None, report)
        await call(role, "select_option", option="primary")
        assert float(hass.states.get(entities[bass]).state) == 63
        assert hass.states.get(entities[role]).state == "secondary"
        await call(seat, "select_option", option="right")
        await call(seat, "select_option", option="left")
    assert hass.states.get(entities[role]).state == "secondary"


async def test_sonic_power_restores_off_before_the_first_feedback(hass, registered_speaker):
    _, _, entities, call = registered_speaker
    power = "controller_switch_sonic_massage"
    seat = "controller_select_seat_side"
    await call(power, "turn_off")
    await call(seat, "select_option", option="right")
    await call(seat, "select_option", option="left")
    assert hass.states.get(entities[power]).state == "off"


async def test_complete_sonic_off_report_wins_over_in_flight_on(hass, registered_speaker):
    from tests.hold_lease_wire import virtual_clock

    _, clients, entities, call = registered_speaker
    client = clients[-1]
    receive = client.start_notify.await_args.args[1]
    report = bytearray.fromhex("a55a0001130c010300020100000108000000003232000232320000")
    power = "controller_switch_sonic_massage"
    seat = "controller_select_seat_side"

    async def report_while_writing(_char, data, **_options):
        if data[5:7] == b"\x0c\x06":
            await asyncio.sleep(2.71)
            receive(None, report)

    client.write_gatt_char.side_effect = report_while_writing
    with virtual_clock():
        await call(power, "turn_on")
        assert hass.states.get(entities[power]).state == "off"
        await call(seat, "select_option", option="right")
        await call(seat, "select_option", option="left")
        assert hass.states.get(entities[power]).state == "off"
        await call("flexsteel_home", "press")
    written = [call.args[1][5:7] for call in client.write_gatt_char.await_args_list]
    assert b"\x0c\x07" not in written
    assert b"\x02\x09" in written


async def test_speaker_services_keep_chosen_settings_per_seat(hass, registered_speaker):
    _, clients, entities, call = registered_speaker
    client = clients[-1]
    receive = client.start_notify.await_args.args[1]
    report = bytearray.fromhex("a55a0001130c010300020100000108000000003232000232320000")
    receive(None, report)
    speaker = "controller_media_player_speaker"
    bass = "controller_number_flexsteel_bass"
    treble = "controller_number_flexsteel_treble"
    mode = "controller_select_flexsteel_playback_mode"
    seat = "controller_select_seat_side"
    await call(bass, "set_value", value=72)
    await call(treble, "set_value", value=36)
    await call(mode, "select_option", option="game")
    await call(speaker, "media_pause")
    await call(speaker, "turn_off")
    await call(seat, "select_option", option="right")
    await call(seat, "select_option", option="left")
    assert float(hass.states.get(entities[bass]).state) == 72
    assert float(hass.states.get(entities[treble]).state) == 36
    assert hass.states.get(entities[mode]).state == "game"
    assert hass.states.get(entities[speaker]).state == "off"
    await call(speaker, "turn_on")
    assert hass.states.get(entities[speaker]).state == "paused"


@pytest.mark.parametrize("complete", [False, True])
async def test_speaker_write_yields_to_a_new_complete_report(hass, registered_speaker, complete):
    from tests.hold_lease_wire import virtual_clock

    _, clients, entities, call = registered_speaker
    client = clients[-1]
    receive = client.start_notify.await_args.args[1]
    report = bytearray.fromhex("a55a0001130c010300020100000108000000003232000232320000")
    bass = "controller_number_flexsteel_bass"
    seat = "controller_select_seat_side"

    async def reply_while_writing(_char, data, **_options):
        if data[5:7] == b"\x0c\x19":
            await asyncio.sleep(2.71)
            latest = report.copy()
            latest[19] = 63
            if not complete:
                latest.pop()
                latest[4] -= 1
            receive(None, latest)

    client.write_gatt_char.side_effect = reply_while_writing
    with virtual_clock():
        receive(None, report)
        await call(bass, "set_value", value=72)
        assert float(hass.states.get(entities[bass]).state) == (63 if complete else 72)
        await call(seat, "select_option", option="right")
        await call(seat, "select_option", option="left")
        assert float(hass.states.get(entities[bass]).state) == (63 if complete else 72)


@pytest.mark.parametrize("partial", [False, True])
async def test_speaker_service_retains_only_successful_settings(hass, registered_speaker, partial):
    from bleak.exc import BleakError
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.adjustable_bed.runtime_data import entry_runtime

    entry, clients, entities, call = registered_speaker
    client = clients[-1]
    receive = client.start_notify.await_args.args[1]
    receive(None, bytearray.fromhex("a55a0001130c010300020100000108000000003232000232320000"))
    bass = "controller_number_flexsteel_bass"
    seat = "controller_select_seat_side"
    await call(bass, "set_value", value=72)
    controller = entry_runtime(hass, entry.entry_id).controller
    send = controller._send

    async def failed_send(*args, **kwargs):
        if partial:
            await send(*args, **kwargs)
        raise BleakError("Setting delivery failed")

    with patch.object(controller, "_send", side_effect=failed_send), pytest.raises(HomeAssistantError):
        await call(bass, "set_value", value=34)
    await call(seat, "select_option", option="right")
    await call(seat, "select_option", option="left")
    assert hass.states.get(entities[bass]).state == ("unknown" if partial else "72.0")


async def test_speaker_write_and_feedback_from_a_dropped_link_do_not_change_replacement_state(
    hass, registered_speaker
):
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.adjustable_bed.beds.flexsteel_pulse.accessories import BASS
    from custom_components.adjustable_bed.runtime_data import entry_runtime

    entry, clients, entities, call = registered_speaker
    old = clients[-1]
    old_receive = old.start_notify.await_args.args[1]
    report = bytearray.fromhex("a55a0001130c010300020100000108000000003232000232320000")
    old_receive(None, report)
    bass = "controller_number_flexsteel_bass"

    def lost_while_completing(_char, data, **_options):
        if data[5:7] == b"\x0c\x19":
            old.is_connected = False
            old.disconnected_callback(old)

    old.write_gatt_char.side_effect = lost_while_completing
    runtime = entry_runtime(hass, entry.entry_id)
    try:
        await call(bass, "set_value", value=72)
    except HomeAssistantError:
        pass  # The transport may report the disconnect before the write result.
    assert runtime.controller_state.get(BASS) != 72
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    replacement = clients[-1]
    assert replacement is not old
    replacement.start_notify.await_args.args[1](None, report)
    stale = report.copy()
    stale[19] = 12
    old_receive(None, stale)
    assert float(hass.states.get(entities[bass]).state) == 50


@pytest.mark.parametrize("model", ("audio", "rush", "sofa_okin", "dot_air", "kuka"))
async def test_air_patterns_send_the_addressed_setter_then_query(connected_bed, model):
    from custom_components.adjustable_bed.select import AdjustableBedControllerSelect
    from tests.hold_lease_wire import virtual_clock

    with virtual_clock():
        bed, client = await connected_bed(model, product_type="sofa")
        selects = {
            spec.key: AdjustableBedControllerSelect(bed, spec)
            for spec in bed.controller.controller_select_specs
        }
        modes = selects["flexsteel_air_mode"]
        assert modes.options == ["mode_1", "mode_2", "mode_3"]
        for side, frames, query in (
            ("left", ("a55aef01010b070301", "a55ae601010b070302", "a55ae101010b070303"), "a55a9201000b0103"),
            ("right", ("a55a9402010b070301", "a55a9d02010b070302", "a55a9a02010b070303"), "a55a3402000b0103"),
        ):
            await selects["seat_side"].async_select_option(side)
            for mode, frame in zip(modes.options, frames, strict=True):
                client.write_gatt_char.reset_mock()
                await modes.async_select_option(mode)
                assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
                    frame, query,
                ]


@pytest.mark.parametrize(
    ("model", "packets", "sensor", "value"),
    (
        ("desk_bt", ("aa0a000803", "aa0a00"), "desk_height", 83),
        ("dot_desk", ("aa1e", "ee0a00"), "smartoffice_desk_status", "temperature_high"),
        ("topsky", ("aea700000100000100", "aea7000004000100"), "smartoffice_tv_mode", "manual"),
        ("topsky_73p", ("aea70000040001",), "smartoffice_tv_status", "overload"),
        ("dot_tv", ("aea70000040001",), "flexsteel_tv_vertical", "down"),
        ("cb2454", ("a50b0000012c00020600000000010000",), "flexsteel_receiver_motor_count", 5),
        ("cb25_star", ("a50d00001122334455667700000000000001", "a50d00001122"), "flexsteel_head_position", 17),
        ("cb254257", ("5abc10020000", "5abc1000"), "flexsteel_receiver_model", "XBUQ"),
        ("yoga_5", ("a55a0001040a0101010f0832",), "heating_pad_remaining", 8),
    ),
)
async def test_receiver_notifications_reach_read_only_entities(connected_bed, model, packets, sensor, value):
    from custom_components.adjustable_bed.sensor import AdjustableBedControllerStateSensor

    bed, client = await connected_bed(model)
    receive = client.start_notify.await_args.args[1]
    for packet in packets:
        receive(None, bytearray.fromhex(packet))
    specs = {spec.key: spec for spec in bed.controller.controller_state_sensor_specs}
    assert AdjustableBedControllerStateSensor(bed, specs[sensor]).native_value == value
    if not app.MODELS[model].motors:
        assert not bed.controller.motor_control_specs
        assert not bed.controller.controller_switch_specs
        assert not bed.controller.controller_select_specs
        client.write_gatt_char.assert_not_awaited()


async def test_dot_air_displays_only_the_selected_seats_feedback(connected_bed):
    from custom_components.adjustable_bed.binary_sensor import (
        AdjustableBedControllerStateBinarySensor,
    )
    from custom_components.adjustable_bed.select import AdjustableBedControllerSelect
    from tests.hold_lease_wire import virtual_clock

    bed, client = await connected_bed("dot_air", product_type="sofa")
    controller = bed.controller
    receive = client.start_notify.await_args.args[1]
    spec = next(s for s in controller.controller_state_binary_sensor_specs if s.key == "flexsteel_rgb_light_active")
    light = AdjustableBedControllerStateBinarySensor(bed, spec)
    receive(None, bytearray.fromhex("a55a00020706070104070632640008"))
    assert light.is_on is None
    seat = next(s for s in controller.controller_select_specs if s.key == "seat_side")
    with virtual_clock():
        await AdjustableBedControllerSelect(bed, seat).async_select_option("right")
    assert light.is_on is True
    assert controller.protocol_diagnostics["seating_state"][2]["rgb_light"]["rgb"] == [128, 255, 0]
    receive(None, bytearray.fromhex("a55a00020706080100070632640008"))
    assert light.is_on is True


async def test_palliser_rgb_offline_keeps_the_last_preset(connected_bed):
    from custom_components.adjustable_bed.binary_sensor import (
        AdjustableBedControllerStateBinarySensor,
    )

    bed, client = await connected_bed("palliser")
    controller = bed.controller
    receive = client.start_notify.await_args.args[1]
    spec = next(s for s in controller.controller_state_binary_sensor_specs if s.key == "flexsteel_rgb_light_active")
    light = AdjustableBedControllerStateBinarySensor(bed, spec)
    receive(None, bytearray.fromhex("ffffff010304193d00000102033207"))
    assert light.is_on is True
    receive(None, bytearray.fromhex("ffffff0203040001000001020332ff"))
    assert light.is_on is False
    assert controller.protocol_diagnostics["receiver_state"]["rgb_light"] == {
        "online": False, "on": False, "remaining_seconds": 60,
        "rgb": [1, 2, 3], "brightness": 0, "preset": 7,
    }


async def test_cb37_optional_feedback_waits_for_configuration(connected_bed):
    bed, client = await connected_bed("cb37")
    receive = client.start_notify.await_args.args[1]
    alarm = bytearray.fromhex("00000003810002350001173b000000")
    receive(None, alarm)
    assert "alarm_2" not in bed.controller.protocol_diagnostics["receiver_state"]
    receive(None, bytearray.fromhex("0000000581000101070301430200000000000000"))
    receive(None, alarm[:-1])
    assert "alarm_2" not in bed.controller.protocol_diagnostics["receiver_state"]
    receive(None, alarm)
    receive(None, bytearray.fromhex("000000048100032aabcdef25"))
    states = bed.controller.protocol_diagnostics["receiver_state"]
    assert states["alarm_2"] == {
        "slot": 2, "repeat": 53, "enabled": True, "hour": 23, "minute": 59, "wake": "none",
    }
    assert states["light"]["rgb"] == [171, 205, 239]
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("model", ("f23", "cb254206", "cb254257", "kneading"))
async def test_f23_eq_preserves_early_noise_and_decodes_signed_bands(connected_bed, model):
    bed, client = await connected_bed(model)
    receive = client.start_notify.await_args.args[1]
    packet = bytearray.fromhex("a50e00c2090000000000000200a521436587819a500742")
    receive(None, packet[:-1])
    state = bed.controller.protocol_diagnostics["receiver_state"]
    assert state == {"noise": {"type": "white", "volume": 5}}
    receive(None, packet)
    assert state["audio_source"] == {"source": "usb", "usb_track": 66}
    assert state["equalizer"] == {
        "bands": {"32": 1, "64": -2, "125": 3, "250": -4, "500": -5, "1000": 6, "2000": -7, "4000": 8},
        "low": 10, "high": 9, "cutoff": 80, "preset": "game",
    }
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(("model", "firmware", "advanced", "compact"), (
    ("cb25_star", "175", False, True),
    ("cb254202", "149", False, True),
    ("cb254202", "150", True, True),
    ("cb254202", "199", True, True),
    ("cb254202", "200", False, True),
    ("f23", "149", True, False),
))
def test_star_alarm_layouts_use_exact_firmware_window(model, firmware, advanced, compact):
    from custom_components.adjustable_bed.codec.okin_flexsteel_feedback import cb25

    options = {"model": model, "f23": model == "f23", "star_code": True,
               "version": int(firmware), "duplicate": False}
    raw = bytes.fromhex("a50c0045060706000203053aaa000908636309001701bbcc02")
    assert not cb25(raw[:16], **options)
    state = cb25(raw, **options)
    assert ("alarm_0" in state) is compact
    assert "alarm_1" not in state
    assert ("advanced_alarm_0" in state) is advanced
    if advanced:
        assert state["advanced_alarm_0"]["duration_minutes"] == 30
        assert state["advanced_alarm_0"]["enabled"] is False
        assert state["advanced_alarm_1"]["enabled"] is True
        assert state["advanced_alarm_1"]["hour"] == 23


@pytest.mark.parametrize(("model", "tone_min"), (("kuka", 0), ("sofa_okin", 1), ("dot_sonic", 1)))
async def test_seat_sonic_minimum_tone_and_fixed_standalone_write_address(connected_bed, model, tone_min):
    from custom_components.adjustable_bed.number import AdjustableBedControllerNumber

    bed, client = await connected_bed(model)
    controller = bed.controller
    receive = client.start_notify.await_args.args[1]
    packet = bytearray.fromhex("a55a0001120c01010001020000001f0000000000fa00016e0003")
    receive(None, packet)
    spec = next(s for s in controller.controller_number_specs if s.key == "flexsteel_bass")
    bass = AdjustableBedControllerNumber(bed, spec)
    assert bass.native_value == tone_min
    if model == "dot_sonic":
        packet[3] = 2
        packet[23] = 23
        receive(None, packet)
        assert controller.protocol_diagnostics["sonic"][2]["intensities"] == (23,)
        assert controller.protocol_diagnostics["sonic"][2]["online"] is True
        slider = next(s for s in controller.controller_number_specs if s.key == "flexsteel_sonic_channel_1")
        assert AdjustableBedControllerNumber(bed, slider).native_value == 100


async def test_dot_air_broadcast_includes_the_complete_record_past_the_declared_size(connected_bed):
    bed, client = await connected_bed("dot_air")
    receive = client.start_notify.await_args.args[1]
    packet = bytearray.fromhex("a55a00ff0e01f00102040104010902031001050201020304")
    receive(None, packet[:-1])
    assert "leg_massage" not in bed.controller.protocol_diagnostics["seating_state"][255]
    receive(None, packet)
    state = bed.controller.protocol_diagnostics["seating_state"][255]
    assert state["cup_light"]["remaining"] == 2
    assert state["leg_massage"]["remaining"] == 1
    assert state["leg_massage"]["intensity"] == 3
    assert state["leg_massage"]["on"] is False
    assert state["leg_massage"]["online"] is True
    receive(None, bytearray.fromhex("a55a00ff0e01f00101040104010902031001"))
    assert state["cup_light"]["online"] is True
    assert state["leg_massage"]["online"] is True
    receive(None, bytearray.fromhex("a55a00ff0801f0010104010401090203"))
    assert state["cup_light"]["online"] is True
    assert state["leg_massage"]["online"] is False


@pytest.mark.parametrize("additional", (False, True))
async def test_cb37_page_zero_satisfies_the_initial_query(connected_bed, additional):
    from custom_components.adjustable_bed.beds.flexsteel_pulse.controller import CONFIG_LOADED
    from tests.hold_lease_wire import virtual_clock

    with virtual_clock():
        bed, client = await connected_bed("cb37")
        receive = client.start_notify.await_args.args[1]
        primary = bytearray.fromhex("0000000581000100070301430200000000000000")
        primary[6] = 3 if additional else 1
        receive(None, primary)
        await asyncio.sleep(0.1)
        assert bed.controller_state.get(CONFIG_LOADED) is (not additional)
        assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == (
            ["2a000005810902ffff00002225124b"] if additional else []
        )
        if additional:
            receive(None, bytearray.fromhex("00000005810003020901000500070000010800ff"))
            assert bed.controller_state.get(CONFIG_LOADED) is True


@pytest.mark.parametrize(("model", "packet", "key", "value"), (
    ("topsky", "aea70000040001", "flexsteel_tv_vertical", "down"),
    ("cb25_star", "a50d00001122334455667700000000000001", "flexsteel_head_position", 17),
    ("desk_bt", "aa0a000803", "desk_height", 83),
    ("yoga_5", "a55a0001040a0101010f0832", "heating_pad_remaining", 8),
))
async def test_passive_feedback_clears_on_disconnect_and_ignores_an_old_link(
    connected_bed, model, packet, key, value,
):
    from custom_components.adjustable_bed.sensor import AdjustableBedControllerStateSensor

    bed, client = await connected_bed(model)
    spec = next(s for s in bed.controller.controller_state_sensor_specs if s.key == key)
    sensor = AdjustableBedControllerStateSensor(bed, spec)
    old_receive = client.start_notify.await_args.args[1]
    old_receive(None, bytearray.fromhex(packet))
    assert sensor.native_value == value
    bed.controller.on_disconnect()
    assert sensor.native_value is None
    await connected_bed(model, coordinator=bed)
    old_receive(None, bytearray.fromhex(packet))
    assert sensor.native_value is None


@pytest.mark.parametrize(("packet_name", "step"), (
    ("DESK_BT_FLX", "bluetooth_disambiguate"),
    ("DESK_BT_", "bluetooth_confirm"),
))
async def test_shared_office_discovery_preserves_smartoffice_route_and_name_provenance(
    hass, enable_custom_integrations, mock_bluetooth_service_info, packet_name, step,
):
    info = mock_bluetooth_service_info
    info.name = info.device.name = "DESK_BT_FLX"
    info.raw = bytes((len(packet_name) + 1, 0x09)) + packet_name.encode()
    info.address = info.device.address = ADDRESS
    info.service_uuids = [app.NUS[0]]
    info.manufacturer_data = {}
    manager = hass.config_entries.flow
    result = await manager.async_init(const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info)
    assert result["step_id"] == step
    if step == "bluetooth_disambiguate":
        result = await manager.async_configure(
            result["flow_id"], {"bed_type_choice": const.BED_TYPE_SMARTOFFICE}
        )
    assert result["step_id"] == "bluetooth_confirm"
    assert form_answers(result)["bed_type"] == "smartoffice:desk_bt"


@pytest.mark.parametrize(("value", "role", "peer"), (
    (0, "single", False), (1, "primary", False), (2, "primary", True),
    (3, "secondary", False), (4, "secondary", True),
))
async def test_stereo_feedback_reaches_the_role_selector_and_peer_state(connected_bed, value, role, peer):
    from custom_components.adjustable_bed.select import AdjustableBedControllerSelect

    bed, client = await connected_bed("dot_sonic")
    spec = next(s for s in bed.controller.controller_select_specs if s.key == "flexsteel_stereo_role")
    select = AdjustableBedControllerSelect(bed, spec)
    report = bytearray.fromhex("a55a0001130c010100020100000108000000003232000232320000")
    report[10] = value
    receive = client.start_notify.await_args.args[1]
    receive(None, report)
    assert select.current_option == role
    assert bed.controller.protocol_diagnostics["sonic"][1]["stereo_peer_connected"] is peer
    assert bed.controller_state["flexsteel_stereo_peer_connected"] is peer
    client.write_gatt_char.assert_not_awaited()


async def test_flex_broadcast_can_mark_an_omitted_module_offline_without_changing_power(connected_bed):
    from custom_components.adjustable_bed.binary_sensor import (
        AdjustableBedControllerStateBinarySensor,
    )

    bed, client = await connected_bed("rush", product_type="sofa")
    controller = bed.controller
    spec = next(s for s in controller.controller_state_binary_sensor_specs if s.key == "flexsteel_sonic_online")
    entity = AdjustableBedControllerStateBinarySensor(bed, spec)
    receive = client.start_notify.await_args.args[1]
    packet = bytearray.fromhex("a55a0001130c010301020100000108000000003232000232320000")
    receive(None, packet)
    packet[3] = 2
    receive(None, packet)
    receive(None, bytearray.fromhex("a55a0001040d0103010f0832"))
    assert entity.is_on is True
    heat_only = bytearray.fromhex("a55a00010801f003010a0104010f0832")
    receive(None, heat_only[:-1])
    assert entity.is_on is True
    receive(None, heat_only)
    assert entity.is_on is False
    assert controller.protocol_diagnostics["sonic"][1]["on"] is True
    assert controller.protocol_diagnostics["sonic"][2]["online"] is True
    assert controller.protocol_diagnostics["accessory_online"][1]["heat"] is True
    assert controller.protocol_diagnostics["accessory_online"][1]["cool"] is False
    receive(None, heat_only[:9])
    assert controller.protocol_diagnostics["accessory_online"][1]["heat"] is True
    receive(None, bytearray.fromhex("a55a00010101f00301"))
    assert controller.protocol_diagnostics["accessory_online"][1]["heat"] is False
    assert controller.protocol_diagnostics["sonic"][2]["online"] is True
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("sonic_prefix", ("", "0c", "0c01", "0c011301"))
async def test_truncated_broadcast_publishes_complete_records_without_marking_sonic_offline(
    connected_bed, sonic_prefix,
):
    from custom_components.adjustable_bed.binary_sensor import (
        AdjustableBedControllerStateBinarySensor,
    )
    from custom_components.adjustable_bed.sensor import AdjustableBedControllerStateSensor

    bed, client = await connected_bed("rush")
    controller = bed.controller
    online_spec = next(
        spec for spec in controller.controller_state_binary_sensor_specs
        if spec.key == "flexsteel_sonic_online"
    )
    timer_spec = next(
        spec for spec in controller.controller_state_sensor_specs
        if spec.key == "heating_pad_remaining"
    )
    online = AdjustableBedControllerStateBinarySensor(bed, online_spec)
    timer = AdjustableBedControllerStateSensor(bed, timer_spec)
    receive = client.start_notify.await_args.args[1]
    receive(None, bytearray.fromhex("a55a0001130c010301020100000108000000003232000232320000"))
    assert online.is_on is True
    assert timer.native_value is None

    receive(None, bytearray.fromhex("a55a00011e01f003010a0104010f0832" + sonic_prefix))

    assert timer.native_value == 8
    assert online.is_on is True


async def test_dot_air_publishes_side_and_cached_cup_light_before_queries(connected_bed):
    from custom_components.adjustable_bed.binary_sensor import (
        AdjustableBedControllerStateBinarySensor,
    )
    from custom_components.adjustable_bed.select import AdjustableBedControllerSelect

    bed, client = await connected_bed("dot_air", product_type="sofa")
    controller = bed.controller
    light_spec = next(
        s for s in controller.controller_state_binary_sensor_specs if s.key == "flexsteel_cup_light_active"
    )
    seat_spec = next(s for s in controller.controller_select_specs if s.key == "seat_side")
    light = AdjustableBedControllerStateBinarySensor(bed, light_spec)
    seat = AdjustableBedControllerSelect(bed, seat_spec)
    receive = client.start_notify.await_args.args[1]
    receive(None, bytearray.fromhex("a55a00010404010101090310"))
    receive(None, bytearray.fromhex("a55a00020404010100090020"))
    assert (seat.current_option, light.is_on) == ("left", True)

    started, release = asyncio.Event(), asyncio.Event()

    async def slow_query(_char, _data, **_options):
        started.set()
        await release.wait()

    client.write_gatt_char.side_effect = slow_query
    published = []
    unsubscribe = bed.register_controller_state_callback(
        lambda _state: published.append((seat.current_option, light.is_on))
    )
    selection = asyncio.create_task(seat.async_select_option("right"))
    try:
        await asyncio.wait_for(started.wait(), 1)
        assert (seat.current_option, light.is_on) == ("right", False)
        assert {value for side, value in published if side == "right"} == {False}
    finally:
        release.set()
        await selection
        unsubscribe()
