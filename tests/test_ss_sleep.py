"""SS-Sleep: the model its Bluetooth name selects, and every key on each model."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.command_scheduler import CommandKind, HoldLease
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.fitting_apps import fitting_app_choices
from custom_components.adjustable_bed.profiles import ss_sleep as app
from scripts import wire_inputs, wire_store
from scripts.wire_snapshot import FakeServices
from tests import ss_sleep_vectors as v
from tests.entity_sends import entity_sends, scenario
from tests.form_helpers import complete, form_fields, marker_default, options_of, start_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _PatchGate
from tests.test_vmatbasic_public import close

ADDRESS = "AA:BB:CC:DD:EE:FF"
BED = const.BED_TYPE_SS_SLEEP
FFE0 = "0000ffe0-0000-1000-8000-00805f9b34fb"
NORDIC = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
WRITE = "0000ffe1-0000-1000-8000-00805f9b34fb"
FULL = v.MODELS["SS200-202"]


@pytest.mark.parametrize(
    ("name", "listed", "model"),
    [
        ("SS-CZ-XX0", True, "SS200-200"), ("SS-CZ-XX1", True, "SS200-200A"),
        ("SS-CZ-XX2", True, "SS200-200M"), ("SS-CZ-XX3", True, "SS200-201M"),
        ("SS-CZ-XX4", True, "SS200-202"), ("CZxxSSxx5", True, "SS300-001"),
        ("SS-CZ-XX6", True, None),
        ("SS-CZ-XX", False, None), ("SS-CZ-XXX0", False, None), ("ss-cz-xx0", False, None),
        ("SSxxxxxx0", False, None), ("", False, None), (None, False, None),
    ],
)
def test_the_name_selects_the_model_the_app_opens(name, listed, model):
    assert app.accepts(name) is listed
    assert app.model_from_name(name) == model


@pytest.fixture
def sighting(mock_bluetooth_service_info):
    def advertise(name, *uuids):
        info = mock_bluetooth_service_info
        info.name = info.device.name = info.advertisement.local_name = name
        info.address = info.device.address = ADDRESS
        info.service_uuids = list(uuids)
        return info

    return advertise


@pytest.mark.parametrize(
    ("name", "uuids", "lead", "offered"),
    [
        ("SS-CZ-XX4", [FFE0], BED, True),
        ("SS-CZ-XX4", [], BED, True),
        # The app lists a ninth character it has no model for, so setup asks.
        ("SS-CZ-XX9", [FFE0], BED, True),
        # Known beds, other services and names the app does not list are left alone.
        ("SS-CZ-XX4", [NORDIC], const.BED_TYPE_RICHMAT, False),
        ("RMTSSCZX4", [FFE0], const.BED_TYPE_CHEERS_Z_SERIES, False),
        ("SS-CZ-XX44", [FFE0], const.BED_TYPE_OCTO, False),
        ("ss-cz-xx4", [FFE0], const.BED_TYPE_OCTO, False),
        ("RC2", [FFE0], const.BED_TYPE_OCTO, False),
        ("QMS4", [FFE0], const.BED_TYPE_SOLACE, False),
    ],
)
def test_only_a_new_bed_is_offered_the_app(sighting, name, uuids, lead, offered):
    info = sighting(name, *uuids)
    found = detect_new_bed(info)
    assert found.bed_type == lead
    assert (BED in {found.bed_type, *(found.ambiguous_types or ())}) is offered
    if offered:
        assert found.confidence < 0.5
        assert (const.BED_TYPE_OCTO in (found.ambiguous_types or ())) is bool(uuids)
    configured = detect_bed_type_detailed(info)
    assert BED not in {configured.bed_type, *(configured.ambiguous_types or ())}


@pytest.mark.parametrize(("name", "fits"), [("SS-CZ-XX4", True), ("SSCZXXXX44", False)])
def test_reconfigure_lists_the_app_only_for_a_name_it_accepts(hass, sighting, name, fits):
    data = {CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_OCTO}
    with patch(
        "homeassistant.components.bluetooth.async_last_service_info", return_value=sighting(name, FFE0)
    ):
        assert (BED in fitting_app_choices(hass, data)) is fits


def _client():
    client = SimpleNamespace(
        address=ADDRESS, is_connected=True, services=FakeServices(wire_inputs.layouts()["ss_sleep"]),
        start_notify=AsyncMock(), stop_notify=AsyncMock(), disconnect=AsyncMock(),
        write_gatt_char=AsyncMock(), read_gatt_char=AsyncMock(),
    )
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    return client


@pytest.mark.parametrize(
    ("character", "model", "motors", "massage"),
    [
        ("0", "SS200-200", 2, False), ("1", "SS200-200A", 2, False), ("2", "SS200-200M", 2, True),
        ("3", "SS200-201M", 2, True), ("4", "SS200-202", 2, True), ("5", "SS300-001", 3, False),
    ],
)
async def test_discovery_preselects_the_model(
    hass, enable_custom_integrations, sighting, character, model, motors, massage
):
    flow = hass.config_entries.flow
    with (
        _PatchGate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(side_effect=lambda *a, **k: _client())),
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await flow.async_init(
            const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=sighting(f"SS-CZ-XX{character}", FFE0)
        )
        assert result["step_id"] == "bluetooth_disambiguate"
        result = await flow.async_configure(result["flow_id"], {"bed_type_choice": BED})
        while result["type"] is not FlowResultType.CREATE_ENTRY:
            if result["type"] is FlowResultType.SHOW_PROGRESS:
                await hass.async_block_till_done()
                result = await flow.async_configure(result["flow_id"])
            else:
                result = await complete(hass, result)
    data = result["data"]
    assert data[const.CONF_BED_TYPE] == BED and data[const.CONF_PRODUCT_TYPE] == model
    assert data[const.CONF_MOTOR_COUNT] == motors and data[const.CONF_HAS_MASSAGE] is massage


@pytest.mark.parametrize("name", [None, "SS-CZ-XX9"])
async def test_the_model_is_asked_when_no_name_tells_it(hass, sighting, name):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": SOURCE_USER}
    info = sighting(name, FFE0) if name else None
    with patch("homeassistant.components.bluetooth.async_last_service_info", return_value=info):
        form = await start_new_bed(flow, "typed", BED, address=ADDRESS)
    assert form["step_id"] == "profile_questions"
    marker, choices = next(
        item for item in form_fields(form["data_schema"]).items() if item[0] == const.CONF_PRODUCT_TYPE
    )
    assert options_of(choices) == list(app.MODELS)
    assert not isinstance(marker_default(marker), str)


@pytest.mark.parametrize("model", list(app.MODELS))
async def test_every_key_of_a_model_is_an_entity_and_no_other(model):
    """Setup's entities send each of the 74 app buttons' frames, on its own model only."""
    sid = BED if model == "SS200-202" else f"{BED}:{model.lower()}"
    drive = await entity_sends(scenario(sid))
    assert not drive.failures
    sent: dict[str, list[str]] = {}
    for send in drive.sends:
        assert send.char == WRITE
        sent.setdefault(send.source, []).append(send.payload.hex())

    keys = dict(v.MODELS[model])
    expected = {}
    for key in [key for key in keys if key.endswith(("_up", "_down"))]:
        axis, _, way = key.rpartition("_")
        expected[f"cover:{axis}:{'open' if way == 'up' else 'close'}"] = (
            [keys.pop(key)] * 10 + [v.STOP] * 6
        )
        # The lock button's frame is the one every Stop sends.
        expected[f"cover:{axis}:stop"] = [v.STOP] * 6
    assert keys.pop("lock", v.STOP) == v.STOP
    for key in {"flat", "anti_snore", "tv", "zero_g"} & keys.keys():
        expected[f"button:preset_{key}:press"] = [keys.pop(key)] * 300
    for key in {"massage_back", "massage_legs"} & keys.keys():
        expected[f"button:{key}:press"] = [v.PRELUDE, keys.pop(key)]
    if off := keys.pop("massage_off", None):
        expected["button:massage_all_off:press"] = [off]
    presets = [keys.pop(key) for key in ("preset_1", "preset_2") if key in keys]
    # Two app buttons with one frame are one entity here.
    for slot, frame in enumerate(dict.fromkeys(presets), 1):
        expected[f"button:preset_memory_{slot}:press"] = [frame]
    light = {keys.pop(key) for key in ("light_on", "light_off") if key in keys}
    assert not keys

    assert {source: frames for source, frames in sent.items() if source in expected} == expected
    assert {
        frame for source, frames in sent.items() if source.startswith("light:") for frame in frames
    } == light
    # Nothing the user can do sends a frame this model's app screen does not have.
    own = {*v.MODELS[model].values(), v.STOP}
    if "massage_back" in v.MODELS[model]:
        own.add(v.PRELUDE)
    assert {frame for frames in sent.values() for frame in frames} == own


@pytest.fixture
async def bed(hass):
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: BED,
        const.CONF_PRODUCT_TYPE: "SS200-202", const.CONF_MOTOR_COUNT: 2,
        const.CONF_HAS_MASSAGE: True, const.CONF_DISABLE_ANGLE_SENSING: True,
    })
    coordinator = AdjustableBedCoordinator(hass, entry)
    client = coordinator._client = _client()
    controller = coordinator._controller = await create_controller(coordinator, BED, None, client)
    await controller.async_on_connect(
        SimpleNamespace(client=client, is_current=lambda: coordinator.client is client)
    )
    coordinator._link_ready = True
    try:
        yield coordinator, client
    finally:
        await close(coordinator)


def _frames(client):
    return [call.args[1].hex() for call in client.write_gatt_char.await_args_list]


async def _hold(coordinator, action, command, seconds):
    lease = HoldLease(owner="card", generation=1, action=action, duration_s=0.95)
    coordinator.claim_hold_lease(lease)
    task = asyncio.create_task(coordinator.async_execute_controller_command(
        command, kind=CommandKind.HOLD, lease=lease,
    ))
    await asyncio.sleep(seconds)
    return task, lease


@pytest.mark.parametrize("end", ["release", "expire", "stop", "cancel", "disconnect"])
async def test_a_movement_always_ends_with_all_six_zero_frames(bed, end):
    """The app sends none after a cancelled touch. Here nothing ends a movement without them."""
    coordinator, client = bed
    with virtual_clock():
        task, lease = await _hold(coordinator, "up", lambda ctrl: ctrl.move_head_up(), 0.25)
        if end == "release":
            await coordinator.async_release_hold(lease.owner, lease.generation)
        elif end == "stop":
            await coordinator.async_stop_command()
        elif end == "cancel":
            task.cancel()
        elif end == "disconnect":
            await coordinator.async_disconnect(serialize_with_commands=True)
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(1)
    refreshes = 10 if end == "expire" else 3
    frames = _frames(client)
    assert frames[:refreshes + 6] == [FULL["head_up"]] * refreshes + [v.STOP] * 6
    assert set(frames[refreshes + 6:]) <= {v.STOP}


async def test_failed_zero_frames_do_not_cost_the_others(bed):
    coordinator, client = bed
    client.write_gatt_char.side_effect = [None] * 10 + [BleakError("busy")] * 5 + [None]
    with virtual_clock():
        await coordinator.controller.move_head_up()
    assert _frames(client) == [FULL["head_up"]] * 10 + [v.STOP] * 6


@pytest.mark.parametrize("control", ["flat", "anti_snore", "tv", "zero_g", "massage_off"])
async def test_a_held_key_ends_with_its_hold_and_sends_no_release(bed, control):
    coordinator, client = bed
    with virtual_clock():
        task, lease = await _hold(
            coordinator, control, lambda ctrl: ctrl.hold_control(control, 1000), 0.25
        )
        await coordinator.async_release_hold(lease.owner, lease.generation)
        await asyncio.gather(task, return_exceptions=True)
    assert _frames(client) == [FULL[control]] * 3


@pytest.mark.parametrize("control", ["massage_back", "massage_legs"])
async def test_a_held_massage_key_sends_its_prelude_once(bed, control):
    coordinator, client = bed
    with virtual_clock():
        task, lease = await _hold(
            coordinator, control, lambda ctrl: ctrl.hold_control(control, 1000), 0.35
        )
        await coordinator.async_release_hold(lease.owner, lease.generation)
        await asyncio.gather(task, return_exceptions=True)
    assert _frames(client) == [v.PRELUDE] + [FULL[control]] * 3


async def test_stop_ends_a_position_early_and_sends_the_zero_frames(bed):
    coordinator, client = bed
    with virtual_clock():
        task = asyncio.create_task(
            coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_zero_g())
        )
        await asyncio.sleep(0.25)
        await coordinator.async_stop_command()
        await asyncio.gather(task, return_exceptions=True)
    assert _frames(client) == [FULL["zero_g"]] * 3 + [v.STOP] * 6


async def test_the_bed_may_use_its_own_long_uuids(bed):
    coordinator, _ = bed
    service, char = "0000FFE0-1212-EFDE-1523-785FEABCD123", "0000FFE1-1212-EFDE-1523-785FEABCD123"
    client = coordinator._client = _client()
    client.services = FakeServices({
        "services": {service: [char]}, "properties": {"*": ["write-without-response", "notify"]},
    })
    await coordinator.controller.async_on_connect(
        SimpleNamespace(client=client, is_current=lambda: True)
    )
    await coordinator.controller.preset_memory(1)
    call = client.write_gatt_char.await_args
    assert (call.args[0].uuid, call.args[1].hex()) == (char, FULL["preset_1"])
    assert call.kwargs["response"] is False


async def test_no_preset_can_be_saved(bed):
    coordinator, client = bed
    controller = coordinator.controller
    assert controller.memory_slot_count == 1 and not controller.supports_memory_programming
    for refused in (controller.program_memory(1), controller.preset_memory(2)):
        with pytest.raises(ServiceValidationError):
            await refused
    client.write_gatt_char.assert_not_awaited()


def test_the_snapshot_is_complete():
    for case in wire_store.load(family=BED)["scenarios"].values():
        wire_store.require_full(case)
