"""芝华仕智能床Z系: the remote its Bluetooth name selects, and every key on each remote."""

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
from custom_components.adjustable_bed.beds.cheers_z_series import CheersZSeriesController
from custom_components.adjustable_bed.command_scheduler import CommandKind, HoldLease
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.fitting_apps import fitting_app_choices
from custom_components.adjustable_bed.profiles import cheers_z_series as app
from scripts import wire_inputs, wire_store
from scripts.wire_snapshot import FakeServices
from tests import cheers_z_series_vectors as v
from tests.entity_sends import entity_sends, scenario
from tests.form_helpers import complete, form_fields, marker_default, options_of, start_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _PatchGate
from tests.test_vmatbasic_public import close

ADDRESS = "AA:BB:CC:DD:EE:FF"
BED = const.BED_TYPE_CHEERS_Z_SERIES
FFE0 = "0000ffe0-0000-1000-8000-00805f9b34fb"
NORDIC = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
WRITE = "0000ffe1-0000-1000-8000-00805f9b34fb"


@pytest.mark.parametrize(
    ("name", "model"),
    [
        ("RMT-CZJM-8", "Z009-A"), ("RMT-CZJM-9", "Z009-B"), ("RMT-CZJM-1", "Z008-B"),
        ("RMT-CZJM-0", "Z008-A"), ("RMT-CZJM-X", "Z009-A"), ("RMT-5", "Z007"),
        ("rmt-CZJM-8", None), ("CZJM-8", None), ("", None), (None, None),
    ],
)
def test_the_name_selects_the_remote_the_app_opens(name, model):
    assert app.remote_from_name(name) == model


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
        ("CZJM-RMT-8", [FFE0], BED, True),
        ("CZJM-RMT-8", [], BED, True),
        ("RMT-5", [FFE0], BED, True),
        # TOP CARE's RMTC rule fits this name too, so setup offers both.
        ("RMTCZJM8", [], BED, True),
        ("RMT-5", [NORDIC], const.BED_TYPE_RICHMAT, False),
        # Known FFE0 beds and names the app does not list keep their detection.
        ("RC2", [FFE0], const.BED_TYPE_OCTO, False),
        ("CZJM-8", [FFE0], const.BED_TYPE_OCTO, False),
        ("QMS4", [FFE0], const.BED_TYPE_SOLACE, False),
        ("HHC0069815CDEF", [FFE0], const.BED_TYPE_MOTOSLEEP, False),
    ],
)
def test_only_a_new_bed_is_offered_the_app(sighting, name, uuids, lead, offered):
    info = sighting(name, *uuids)
    found = detect_new_bed(info)
    assert found.bed_type == lead
    assert (BED in {found.bed_type, *(found.ambiguous_types or ())}) is offered
    if offered:
        assert found.confidence < 0.5
        if uuids:
            assert const.BED_TYPE_OCTO in found.ambiguous_types
        if name.startswith("RMTC"):
            assert const.BED_TYPE_TOPCARE in found.ambiguous_types
    configured = detect_bed_type_detailed(info)
    assert BED not in {configured.bed_type, *(configured.ambiguous_types or ())}


@pytest.mark.parametrize(("name", "fits"), [("CZJM-RMT-8", True), ("CZJM-8", False)])
def test_reconfigure_lists_the_app_only_for_a_name_it_accepts(hass, sighting, name, fits):
    data = {CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_OCTO}
    with patch(
        "homeassistant.components.bluetooth.async_last_service_info", return_value=sighting(name, FFE0)
    ):
        assert (BED in fitting_app_choices(hass, data)) is fits


def _client(layout="cheers_z_series"):
    client = SimpleNamespace(
        address=ADDRESS, is_connected=True, services=FakeServices(wire_inputs.layouts()[layout]),
        start_notify=AsyncMock(), stop_notify=AsyncMock(), disconnect=AsyncMock(),
        write_gatt_char=AsyncMock(), read_gatt_char=AsyncMock(),
    )
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    return client


@pytest.mark.parametrize(
    ("name", "model", "motors", "massage"),
    [("CZJM-RMT-9", "Z009-B", 3, True), ("CZJM-RMT-0", "Z008-A", 2, False), ("RMT-5", "Z007", 2, False)],
)
async def test_discovery_preselects_the_model(
    hass, enable_custom_integrations, sighting, name, model, motors, massage
):
    flow = hass.config_entries.flow
    with (
        _PatchGate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(side_effect=lambda *a, **k: _client())),
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await flow.async_init(
            const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=sighting(name, FFE0)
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


async def test_a_typed_address_must_choose_the_model(hass):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": SOURCE_USER}
    with patch("homeassistant.components.bluetooth.async_last_service_info", return_value=None):
        form = await start_new_bed(flow, "typed", BED, address=ADDRESS)
    assert form["step_id"] == "profile_questions"
    marker, choices = next(
        item for item in form_fields(form["data_schema"]).items() if item[0] == const.CONF_PRODUCT_TYPE
    )
    assert options_of(choices) == list(app.REMOTES)
    assert not isinstance(marker_default(marker), str)


@pytest.mark.parametrize("model", list(app.REMOTES))
async def test_every_key_of_a_model_is_an_entity_and_no_other(model):
    sid = BED if model == "Z009-A" else f"{BED}:{model.lower()}"
    drive = await entity_sends(scenario(sid))
    sent = {}
    for send in drive.sends:
        assert send.char == WRITE
        sent.setdefault(send.source, []).append(send.payload.hex())

    expected = {}
    for key, frame in v.MOTORS[model].items():
        axis, _, way = key.rpartition("_")
        expected[f"cover:{axis}:{'open' if way == 'up' else 'close'}"] = [frame] * 10 + [v.STOP] * 2
        expected[f"cover:{axis}:stop"] = [v.STOP] * 2
    expected["button:preset_flat:press"] = [v.FLAT] * 300
    if model.endswith("A"):
        expected.update({f"button:{key}:press": [frame] * 3 for key, frame in v.PRESETS.items()})
    if model.endswith("B"):
        for key, frame in v.MASSAGE.items():
            label = "massage_all_off" if key == "massage_off" else key
            expected[f"button:{label}:press"] = [v.PRELUDE, frame]
    if model != "Z007":
        expected.update({f"button:preset_memory_{s}:press": [f] * 3 for s, f in v.RECALL.items()})
        expected.update({f"button:program_memory_{s}:press": [f] * 3 for s, f in v.SAVE.items()})
        expected["button:toggle_light:press"] = [v.PRELUDE, v.LIGHT]
    # Every other source stops the bed, saves after confirmation or toggles the light.
    assert {source: frames for source, frames in sent.items() if source in expected} == expected
    known = {frame for frames in expected.values() for frame in frames} | {v.STOP}
    if model != "Z007":
        known |= set(v.SAVE.values())
    assert {frame for frames in sent.values() for frame in frames} <= known


@pytest.fixture
async def bed(hass):
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: BED,
        const.CONF_PRODUCT_TYPE: "Z009-B", const.CONF_MOTOR_COUNT: 3,
        const.CONF_HAS_MASSAGE: True, const.CONF_DISABLE_ANGLE_SENSING: True,
    })
    coordinator = AdjustableBedCoordinator(hass, entry)
    client = coordinator._client = _client()
    controller = coordinator._controller = await create_controller(coordinator, BED, None, client)
    assert isinstance(controller, CheersZSeriesController)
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


async def _hold(coordinator, seconds):
    lease = HoldLease(owner="card", generation=1, action="up", duration_s=0.95)
    coordinator.claim_hold_lease(lease)
    task = asyncio.create_task(coordinator.async_execute_controller_command(
        lambda ctrl: ctrl.move_back_up(), kind=CommandKind.HOLD, lease=lease,
    ))
    await asyncio.sleep(seconds)
    return task, lease


@pytest.mark.parametrize("end", ["release", "expire", "stop", "cancel", "disconnect"])
async def test_a_movement_always_ends_with_both_zero_frames(bed, end):
    coordinator, client = bed
    with virtual_clock():
        task, lease = await _hold(coordinator, 0.25)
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
    # TV31: refreshes 100 ms apart, then the release pair. Stop may repeat the pair.
    assert frames[:refreshes + 2] == [v.SHARED["back_up"]] * refreshes + [v.STOP] * 2
    assert set(frames[refreshes + 2:]) <= {v.STOP}
    assert client.disconnect.await_count == (end == "disconnect")


async def test_a_release_never_moves_to_a_new_link(bed):
    coordinator, client = bed
    other = _client()
    client.write_gatt_char.side_effect = lambda *a, **k: setattr(coordinator, "_client", other)
    with virtual_clock(), pytest.raises(ConnectionError):
        await coordinator.controller.move_back_up()
    other.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("error", [BleakError("busy"), TimeoutError()])
async def test_a_failed_zero_frame_does_not_cost_the_other(bed, error):
    coordinator, client = bed
    failures = [None] * 10 + [error, None]
    client.write_gatt_char.side_effect = failures
    with virtual_clock():
        await coordinator.controller.move_back_up()
        assert _frames(client) == [v.SHARED["back_up"]] * 10 + [v.STOP] * 2
        client.write_gatt_char.side_effect = BleakError("gone")
        with pytest.raises(BleakError):
            await coordinator.controller.stop_all()


async def test_flat_ends_with_its_hold_and_sends_no_release(bed):
    coordinator, client = bed
    lease = HoldLease(owner="card", generation=1, action="flat", duration_s=1)
    with virtual_clock():
        coordinator.claim_hold_lease(lease)
        task = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.hold_control("flat", 1000), kind=CommandKind.HOLD, lease=lease,
        ))
        await asyncio.sleep(0.25)
        await coordinator.async_release_hold(lease.owner, lease.generation)
        await asyncio.gather(task, return_exceptions=True)
        assert _frames(client) == [v.FLAT] * 3

        # Writes slower than the refresh do not stretch a press past its 30 seconds.
        async def slow(*_args, **_kwargs):
            await asyncio.sleep(0.25)

        client.write_gatt_char.side_effect = slow
        for hold in (
            lambda ctrl: ctrl.preset_flat(),
            lambda ctrl: ctrl.hold_control("flat", 60_000),  # The action's own maximum.
        ):
            started = asyncio.get_running_loop().time()
            await hold(coordinator.controller)
            assert asyncio.get_running_loop().time() - started <= 30.25


async def test_the_key_follows_the_prelude_by_100_ms_on_a_slow_link(bed):
    coordinator, client = bed
    sent = []

    async def write(_char, frame, *, response):
        sent.append((round(asyncio.get_running_loop().time() - started, 3), frame.hex()))
        await asyncio.sleep(0.04)

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        started = asyncio.get_running_loop().time()
        await coordinator.controller.massage_off()
    assert sent == [(0, v.PRELUDE), (0.1, v.MASSAGE["massage_off"])]


async def test_stop_ends_flat_early(bed):
    coordinator, client = bed
    with virtual_clock():
        task = asyncio.create_task(
            coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
        )
        await asyncio.sleep(0.25)
        await coordinator.async_stop_command()
        await asyncio.gather(task, return_exceptions=True)
    assert _frames(client) == [v.FLAT] * 3 + [v.STOP] * 2


async def test_stop_between_the_prelude_and_the_key_drops_the_key(bed):
    coordinator, client = bed
    with virtual_clock():
        task = asyncio.create_task(
            coordinator.async_execute_controller_command(lambda ctrl: ctrl.lights_toggle())
        )
        await asyncio.sleep(0.05)
        await coordinator.async_stop_command()
        await asyncio.gather(task, return_exceptions=True)
    assert _frames(client) == [v.PRELUDE, v.STOP, v.STOP]


async def test_a_save_needs_confirmation(bed):
    coordinator, client = bed
    controller = coordinator.controller
    with virtual_clock():
        with pytest.raises(ServiceValidationError):
            await controller.program_memory(1)
        assert _frames(client) == []
        for slot in (1, 2):
            await controller.program_memory_confirmed(slot)
        with pytest.raises(ServiceValidationError):
            await controller.program_memory_confirmed(3)
    assert _frames(client) == [v.SAVE[1]] * 3 + [v.SAVE[2]] * 3
    saves = [spec for spec in controller.controller_button_specs if spec.key.startswith("program")]
    assert len(saves) == 2 and all(spec.enforce_confirmation for spec in saves)


async def test_a_bed_without_the_write_characteristic_is_refused(bed):
    coordinator, _ = bed
    client = _client("swiss_sense")
    with pytest.raises(BedNotConnectedError):
        await coordinator.controller.async_on_connect(
            SimpleNamespace(client=client, is_current=lambda: True)
        )


def test_the_snapshot_is_complete():
    for case in wire_store.load(family=BED)["scenarios"].values():
        wire_store.require_full(case)
