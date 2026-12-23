"""Serta Motion Signature Remote 1.8 (9), from setup through the live writer."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import voluptuous as vol
from bleak import BleakClient
from bleak.backends.device import BLEDevice
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.adapter import AdapterSelectionResult
from custom_components.adjustable_bed.beds.reverie.controller import MASSAGE_HEAD_INTENSITY
from custom_components.adjustable_bed.beds.reverie.remote import ReverieRemoteController
from custom_components.adjustable_bed.codec import reverie as codec
from custom_components.adjustable_bed.config_flow import (
    AdjustableBedConfigFlow,
    _confident_auto_detect,
)
from custom_components.adjustable_bed.detection import (
    detect_bed_type_detailed,
    get_bed_type_options,
)
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import (
    build_pair_entry_data,
    supports_single_address_pairing,
)
from custom_components.adjustable_bed.profiles.reverie_remote import SERTA
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.form_helpers import finish_new_bed, form_fields, options_of, start_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_detection import _make_service_info
from tests.test_reverie_remote import build_link, written

APP = const.BED_TYPE_SERTA_MOTION_SIGNATURE
SERVICE = "1b1d9641-b942-4da8-89cc-98e6a58fbd93"
CHAR = "6af87926-dc79-412e-a3e0-5f85c2d55de2"
ADDRESSES = ("AA:BB:CC:DD:EE:12", "AA:BB:CC:DD:EE:13")


def test_frozen_frames():
    data = json.loads((Path(__file__).parent / "fixtures/serta_motion_signature.json").read_text())
    assert len(data["vectors"]) == 277
    assert len({site for site, _, _ in data["vectors"]}) == 42
    for site, inputs, expected in data["vectors"]:
        template = inputs["template"]
        payload = bytearray.fromhex(data["templates"][template])[1:-1]
        if template == "setNL":
            frame = codec.nightlight_brightness(inputs["progress"])
        elif template == "setTO":
            seconds = (inputs["hour"] * 60 + inputs["minute"]) * 60
            frame = codec.nightlight_timeout(seconds if inputs["enabled"] else 0)
        else:
            if "offset" in inputs:
                payload[0] += inputs["offset"]
            if "value" in inputs:
                payload[1] = inputs["value"]
            frame = codec.frame(payload)
        assert frame == bytes.fromhex(expected), (site, inputs)


def test_americas_sleep_specialists_frames_are_all_serta_frames():
    """America's Sleep Specialists 1.3 (3) is the same app, so it adds no frame."""
    data = json.loads((Path(__file__).parent / "fixtures/serta_motion_signature.json").read_text())
    frames = {
        "550154", "550257", "550356", "550451", "55ffaa", "550550", "551540", "551643",
        "551144", "551247", "551346", "551441", "552174", "552277", "552376", "552471",
        "553164", "553267", "553366", "553461", "550055", "553560", "554114", "554217",
        "55540a0b", "55530a0c", "5555", "55530503", "55540504", "55530107", "55540100",
        "5551191d", "55510004", "55516460", "55520a0d", "55520007", "55526463",
        "555f0000", "555f003c", "555f012c", "555f0e10", "555fffff",
        "555a00f4", "555a018d", "555a0287", "555a041e", "555a06b4", "555a0aeb",
        "555a11c7", "555a1cf3", "555a2f24", "555a4cc3", "555a7cfe",
    }  # fmt: skip
    assert len(frames) == 53
    assert frames <= {expected.replace(" ", "").lower() for _, _, expected in data["vectors"]}


@pytest.mark.parametrize("name", ["Reverie", "reverie", "Reverie Plus"])
@pytest.mark.parametrize("services", [[], [SERVICE]])
def test_shared_advertisement_offers_explicit_choice(name, services):
    result = detect_bed_type_detailed(_make_service_info(name=name, service_uuids=services))
    assert (APP in (result.ambiguous_types or ())) == (name == "Reverie")
    assert _confident_auto_detect(result) == (const.BED_TYPE_REVERIE if services else None)
    for app in ("Serta Motion Signature", "America's Sleep Specialists"):
        assert [row["value"] for row in get_bed_type_options() if app in row["label"]] == [APP]
    assert not supports_single_address_pairing(APP)


async def test_discovery_offers_all_remote_apps(
    hass, enable_custom_integrations, mock_bluetooth_service_info
):
    info = mock_bluetooth_service_info
    info.name, info.service_uuids = "Reverie", [SERVICE]
    result = await hass.config_entries.flow.async_init(
        const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
    )
    assert result["step_id"] == "bluetooth_disambiguate"
    choices = options_of(form_fields(result["data_schema"])["bed_type_choice"])
    assert {const.BED_TYPE_REVERIE, const.BED_TYPE_REVERIE_REMOTE, APP} <= set(choices)
    hass.config_entries.flow.async_abort(result["flow_id"])


@pytest.mark.parametrize("mismatch", ["address", "service", "duplicate", "read_only"])
async def test_mismatched_writer_is_never_used(mismatch):
    _, coordinator, session, writer = build_link()
    client = session.client
    coordinator.address = client.address = ADDRESSES[0]
    controller = ReverieRemoteController(coordinator, profile=SERTA)
    session.async_start_notify = controller.start_notify
    if mismatch == "address":
        client.address = ADDRESSES[1]
    elif mismatch == "service":
        client.services[0].uuid = CHAR
    elif mismatch == "duplicate":
        client.services[0].characteristics.append(writer)
    else:
        writer.properties = ("read", "notify")
    with pytest.raises(BedNotConnectedError):
        await controller.async_on_connect(session)
    with pytest.raises(BedNotConnectedError):
        await controller.preset_memory(1)
    client.write_gatt_char.assert_not_awaited()


async def _selection(hass, address):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": SOURCE_USER}
    flow._async_transport_note = AsyncMock(return_value="")
    form = await start_new_bed(flow, "typed", APP, address=address)
    with patch.object(flow, "_verification_possible", return_value=False):
        result = await finish_new_bed(flow, form)
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    assert result["data"][const.CONF_BED_TYPE] == APP
    assert result["data"][CONF_ADDRESS] == address
    return result["data"]


@pytest.fixture(params=["Normal", "King"])
async def bed(
    request,
    hass,
    monkeypatch,
    enable_custom_integrations,
    mock_coordinator_connected,
    mock_establish_connection,
):
    addresses = ADDRESSES if request.param == "King" else ADDRESSES[:1]
    selections = [await _selection(hass, address) for address in addresses]
    data = (
        selections[0] if len(selections) == 1 else build_pair_entry_data(*selections, name="King")
    )
    clients = {}
    for address in addresses:
        client = clients[address] = MagicMock(spec=BleakClient, address=address, is_connected=True)
        writer = SimpleNamespace(
            uuid=CHAR, handle=3, properties=["write", "notify"], descriptors=[]
        )
        client.services = [SimpleNamespace(uuid=SERVICE, characteristics=[writer])]
        client.disconnect.side_effect = lambda c=client: setattr(c, "is_connected", False)
    mock_establish_connection.side_effect = lambda _cls, device, *_args, **_kwargs: clients[
        device.address
    ]
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.select_adapter",
        AsyncMock(
            side_effect=lambda _ha, address, *_args, **_kwargs: AdapterSelectionResult(
                BLEDevice(address, "Reverie", {}),
                "local",
                -55,
                True,
                ["local"],
            )
        ),
    )
    entry = MockConfigEntry(domain=const.DOMAIN, data=data, version=5, minor_version=11)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    try:
        [device] = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        runtime = entry_runtime(hass, entry.entry_id)
        for client in clients.values():
            client.write_gatt_char.assert_not_awaited()

        async def act(action, **fields):
            await hass.services.async_call(
                const.DOMAIN,
                action,
                {"device_id": device.id, **fields},
                blocking=True,
            )

        yield runtime, act, list(clients.values())
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_user_controls_and_confirmed_slot_only(bed):
    runtime, act, clients = bed
    for slot in range(1, 5):
        with pytest.raises(ServiceValidationError) as error:
            await act("save_preset", preset=slot)
        assert error.value.translation_key == "button_confirmation_required"
        await act("save_preset", preset=slot, confirmed=True)
        await act("goto_preset", preset=slot)
    for client in clients:
        assert written(client) == [
            "552174",
            "551144",
            "552277",
            "551247",
            "552376",
            "551346",
            "552471",
            "551441",
        ]
        client.write_gatt_char.reset_mock()
    with virtual_clock():
        await act("hold_control", control="flat", duration=0.35)
        await act("hold_control", control="massage_head_down", duration=0.4)
    for client in clients:
        assert written(client) == ["550550", "55ffaa", "553366", "550055"]
    children = list(runtime.children.values()) if len(clients) == 2 else [runtime]
    for child in children:
        controller = child.controller
        assert child.controller_state.get(MASSAGE_HEAD_INTENSITY) is None
        assert (
            not controller.position_number_specs and not controller.supports_direct_position_control
        )
        assert all(
            spec.native_unit_of_measurement is None for spec in controller.controller_number_specs
        )
        assert not controller.supports_clock_sync and controller.alarm_capability is None
    if len(clients) == 2:
        await act("goto_preset", preset=2, side="right")
        assert written(clients[1]) == [*written(clients[0]), "551247"]


async def test_wake_up_runs_only_selected_stages(bed):
    _, act, clients = bed
    with pytest.raises(vol.Invalid):
        await act("serta_wake_up", head_massage=1, foot_target=101)
    await act("serta_wake_up", auto_off_seconds=0)
    for client in clients:
        client.write_gatt_char.assert_not_awaited()
    with virtual_clock():
        await act(
            "serta_wake_up",
            head_massage=5,
            foot_massage=5,
            head_target=25,
            foot_target=10,
            auto_off_seconds=3,
        )
        await act("serta_wake_up", foot_target=0)
    for client in clients:
        assert written(client) == [
            "55530503",
            "55540504",
            "5551191d",
            "55520a0d",
            "550550",
            "553560",
            "55520007",
        ]


async def test_stop_during_wake_cancels_later_movement(bed):
    _, act, clients = bed
    sent = [asyncio.Event() for _ in clients]
    for client, event in zip(clients, sent, strict=True):
        client.write_gatt_char.side_effect = lambda *_args, ready=event, **_kwargs: ready.set()
    wake = asyncio.create_task(
        act("serta_wake_up", head_target=25, foot_target=10, auto_off_seconds=0)
    )
    async with asyncio.timeout(3):
        await asyncio.gather(*(event.wait() for event in sent))
        await act("serta_wake_up", auto_off_seconds=0)
        assert not wake.done()
        await act("stop_all")
        await wake
    for client in clients:
        assert written(client) == ["5551191d", "55ffaa"]


async def test_replacement_wake_interrupts_old_lift_and_auto_off(bed):
    _, act, clients = bed
    sent = [asyncio.Event() for _ in clients]
    for client, event in zip(clients, sent, strict=True):
        client.write_gatt_char.side_effect = lambda *_args, ready=event, **_kwargs: ready.set()
    with virtual_clock() as clock:
        first = asyncio.create_task(
            act("serta_wake_up", head_target=25, foot_target=10, auto_off_seconds=300)
        )
        await asyncio.gather(*(event.wait() for event in sent))
        await act("serta_wake_up", foot_target=0)
        await first
        assert clock.elapsed < 30
    for client in clients:
        assert written(client) == ["5551191d", "55520007"]


@pytest.mark.parametrize("bed", ["King"], indirect=True)
async def test_king_side_stop_releases_both_lanes_after_peer_finishes(bed):
    _, act, clients = bed
    sent = [asyncio.Event() for _ in clients]
    for client, event in zip(clients, sent, strict=True):
        client.write_gatt_char.side_effect = lambda *_args, ready=event, **_kwargs: ready.set()
    with virtual_clock():
        wake = asyncio.create_task(act("serta_wake_up", head_target=25, foot_target=10))
        async with asyncio.timeout(40):
            await asyncio.gather(*(event.wait() for event in sent))
            await act("stop_all", side="left")
            await wake
            await act("goto_preset", preset=2)
    assert written(clients[0]) == ["5551191d", "55ffaa", "551247"]
    assert written(clients[1]) == ["5551191d", "55520a0d", "551247"]


@pytest.mark.parametrize("bed", ["King"], indirect=True)
async def test_king_waits_for_both_receivers_before_moving(bed, monkeypatch):
    runtime, act, clients = bed
    right = runtime.children["right"]
    monkeypatch.setattr(right, "async_ensure_connected", AsyncMock(return_value=False))
    with pytest.raises(HomeAssistantError):
        await act("serta_wake_up", head_target=25)
    for client in clients:
        client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("bed", ["King"], indirect=True)
async def test_king_link_lost_after_commit_prevents_first_lift(bed, monkeypatch):
    runtime, act, clients = bed
    right = runtime.children["right"]
    commit = right.commit_prepared_command

    def drop_after_commit(handle):
        commit(handle)
        if "*" in handle.context.resources:  # The group, after live preflight.
            clients[1].is_connected = False
            right.controller.on_disconnect()

    monkeypatch.setattr(right, "commit_prepared_command", drop_after_commit)
    with pytest.raises(HomeAssistantError):
        await act("serta_wake_up", head_target=25)
    for client in clients:
        assert "5551191d" not in written(client)


@pytest.mark.parametrize("bed", ["King"], indirect=True)
@pytest.mark.parametrize("lost_side", ["right", "left"])
async def test_king_disconnect_interrupts_both_wake_delays(bed, lost_side):
    runtime, act, clients = bed
    started = asyncio.Event()

    async def slower_write(*args, **kwargs):
        await asyncio.sleep(1)
        started.set()

    clients[1].write_gatt_char.side_effect = slower_write
    with virtual_clock() as clock:
        wake = asyncio.create_task(act("serta_wake_up", head_target=25, foot_target=10))
        await asyncio.wait_for(started.wait(), 5)
        if lost_side == "left":
            # Halfway between the two foot lifts, the faster half is done.
            await asyncio.sleep(29.5)
            assert "55520a0d" in written(clients[0])
        else:
            await asyncio.sleep(1)
        clients[0 if lost_side == "left" else 1].is_connected = False
        runtime.children[lost_side].controller.on_disconnect()
        with pytest.raises(HomeAssistantError):
            await wake
        if lost_side == "right":
            assert clock.elapsed < 30
            assert "55520a0d" not in written(clients[0])
    assert "55520a0d" not in written(clients[1])


async def test_per_receiver_controls(hass, bed):
    _, _, clients = bed
    registry = er.async_get(hass)

    async def send(client, domain, action, key, **fields):
        entity = registry.async_get_entity_id(domain, const.DOMAIN, f"{client.address}_{key}")
        assert entity, key
        await hass.services.async_call(
            domain, action, {"entity_id": entity, **fields}, blocking=True
        )

    for client in clients:
        with pytest.raises(ServiceValidationError):
            await send(client, "button", "press", "program_memory_2")
        await send(client, "button", "press", "toggle_light")
        await send(client, "number", "set_value", "light_level", value=0)
        await send(client, "select", "select_option", "light_timer", option="5 min")
        await send(client, "number", "set_value", "light_level", value=10)
        await send(client, "select", "select_option", "light_timer", option="1093 min")
        await send(client, "button", "press", "reverie_remote_full_body")
        await send(
            client, "select", "select_option", "controller_select_reverie_massage_wave", option="2"
        )
        await send(
            client, "number", "set_value", "controller_number_reverie_remote_back_target", value=100
        )
        await send(client, "button", "press", "reverie_remote_flat_massage_off")
        assert written(client) == [
            "5555",
            "555a00f4",
            "555f0000",
            "555f012c",
            "555a7cfe",
            "555f012c",
            "555fffff",
            "55540a0b",
            "55530a0c",
            "553560",
            "554217",
            "55516460",
            "550550",
            "553560",
        ]
