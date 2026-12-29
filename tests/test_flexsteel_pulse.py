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
from tests.form_helpers import form_answers, past_fitting_apps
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
    info.manufacturer_data = {178: b"\xa6\xa8"} if model == "dot_air" else {}
    service, write, notify = chosen.gatt
    services = FakeServices(
        {
            "services": {service: [write, notify]},
            "properties": {write: ["write-without-response"], notify: ["notify"]},
        }
    )
    client = SimpleNamespace(
        address=ADDRESS,
        is_connected=True,
        services=services,
        disconnect=AsyncMock(),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        read_gatt_char=AsyncMock(),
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
    if model in ("cb37", "elevate"):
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
        client = SimpleNamespace(
            address=ADDRESS,
            is_connected=True,
            start_notify=AsyncMock(),
            stop_notify=AsyncMock(),
            write_gatt_char=AsyncMock(),
            disconnect=AsyncMock(),
            services=FakeServices(
                {
                    "services": {service: [write, notify]},
                    "properties": {write: ["write-without-response"], notify: ["notify"]},
                }
            ),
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
        assert hass.states.get(entities[role]).state == "secondary"


async def test_complete_feedback_during_stereo_write_preserves_delivered_role(hass, registered_speaker):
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
            report[19] = 63
            receive(None, report)

    client.write_gatt_char.side_effect = reply_while_writing
    with virtual_clock():
        receive(None, report)
        await call(role, "select_option", option="primary")
        assert float(hass.states.get(entities[bass]).state) == 63
        assert hass.states.get(entities[role]).state == "primary"
        await call(seat, "select_option", option="right")
        await call(seat, "select_option", option="left")
    assert hass.states.get(entities[role]).state == "primary"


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
