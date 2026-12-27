"""Purple Powerbase 2.26 (iPhone), from setup to the frames each module gets."""

import asyncio
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from bleak import BleakClient
from bleak.backends.device import BLEDevice
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.adapter import AdapterSelectionResult
from custom_components.adjustable_bed.beds.reverie.purple import MAINS_POWER
from custom_components.adjustable_bed.config_flow import (
    AdjustableBedConfigFlow,
    _confident_auto_detect,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import (
    detect_bed_type_detailed,
    detect_new_bed,
    get_bed_type_options,
)
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.profiles import purple_powerbase as app
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.form_helpers import form_fields, options_of, start_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_detection import _make_service_info

APP = const.BED_TYPE_PURPLE_POWERBASE
ADDRESS = "AA:BB:CC:DD:EE:21"
SERVICE_108 = "1b1d9641-b942-4da8-89cc-98e6a58fbd93"
SERVICE_110 = "db801000-f324-29c3-38d1-85c0c2e86885"
DATA_108 = "6af87926-dc79-412e-a3e0-5f85c2d55de2"
FIRMWARE = "00001534-1212-efde-1523-785feabcd123"
VECTORS = json.loads((Path(__file__).parent / "fixtures/purple_powerbase.json").read_text())


def char(number: str) -> str:
    return f"db80{number.lower()}-f324-29c3-38d1-85c0c2e86885"


class Services(list):
    """The part of Bleak's service table the integration reads."""

    def get_service(self, uuid):
        return next((service for service in self if service.uuid == str(uuid)), None)

    def get_characteristic(self, uuid):
        return next(
            (c for service in self for c in service.characteristics if c.uuid == str(uuid)), None
        )


def bed_client(module, *, firmware=b"\x03\x01", third_motor=True, reads=None):
    """A module of the bed: its services, its reads and the app's notifications."""
    if module == "108":
        uuids, service = [DATA_108], SERVICE_108
    else:
        uuids = [char(n) for n in (
            "1021", "1022", "1041", "1042", "1060", "1061", "1080", "10A0", "10B0", "10C0", "10D0",
        )]
        uuids += [char("1020"), char("1040")] if third_motor else []
        uuids.append(FIRMWARE)
        service = SERVICE_110
    client = MagicMock(spec=BleakClient, address=ADDRESS, is_connected=True, mtu_size=100)
    client.services = Services([SimpleNamespace(uuid=service, handle=1, characteristics=[
        SimpleNamespace(
            uuid=uuid, handle=index + 2, properties=["read", "write", "notify"], descriptors=[]
        )
        for index, uuid in enumerate(uuids)
    ])])
    values = {FIRMWARE: firmware, char("10B0"): b"\x01", **(reads or {})}
    client.values = values
    client.read_gatt_char.side_effect = lambda uuid, **_: bytearray(values.get(str(uuid), b"\0"))
    client.handlers = {}

    async def start_notify(uuid, handler, **_kwargs):
        client.handlers[str(uuid)] = handler

    client.start_notify.side_effect = start_notify
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    return client


def written(client):
    """The frames sent since the last look, as the report writes them."""
    rows = []
    for call in client.write_gatt_char.await_args_list:
        uuid, data = getattr(call.args[0], "uuid", call.args[0]), bytes(call.args[1])
        assert call.kwargs["response"] is True
        prefix = "" if uuid == DATA_108 else f"{uuid[4:8].upper()}: "
        rows.append(prefix + data.hex(" ").upper())
    client.write_gatt_char.reset_mock()
    return " | ".join(rows)


async def setup_data(hass, base, address=ADDRESS):
    """Add the bed as a user does: the app, then the base from its list."""
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": SOURCE_USER}
    flow._async_transport_note = AsyncMock(return_value="")
    form = await start_new_bed(flow, "typed", APP, address=address)
    assert form["step_id"] == "profile_questions"
    fields = form_fields(form["data_schema"])
    assert set(options_of(fields[const.CONF_PROTOCOL_VARIANT])) == set(app.BASES)
    with patch.object(flow, "_verification_possible", return_value=False):
        result = await flow.async_step_profile_questions({
            const.CONF_PROTOCOL_VARIANT: base, const.CONF_DISABLE_ANGLE_SENSING: False,
        })
        if result["type"] is FlowResultType.FORM:
            result = await flow.async_step_finish_settings({})
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    return result["data"]


@pytest.fixture
def add_bed(
    hass, monkeypatch, enable_custom_integrations, mock_coordinator_connected,
    mock_establish_connection,
):
    """Set a bed up and return its client, action caller and entity lookup."""
    entries = []

    async def add(name, base="Purple Power Base", **options):
        module = app.RECEIVERS[name].module
        client = bed_client(module, **options)
        data = await setup_data(hass, base)

        async def connect(*_args, **_kwargs):
            client.is_connected = True
            return client

        mock_establish_connection.side_effect = connect
        monkeypatch.setattr(
            "custom_components.adjustable_bed.coordinator_connection.select_adapter",
            AsyncMock(return_value=AdapterSelectionResult(
                BLEDevice(ADDRESS, name, {}), "local", -55, True, ["local"]
            )),
        )
        entry = MockConfigEntry(domain=const.DOMAIN, data=data, version=5, minor_version=14)
        entry.add_to_hass(hass)
        entries.append(entry)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        [device] = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)

        async def act(action, **fields):
            await hass.services.async_call(
                const.DOMAIN, action, {"device_id": device.id, **fields}, blocking=True
            )

        def entity(platform, key):
            entity_id = er.async_get(hass).async_get_entity_id(
                platform, const.DOMAIN, f"{ADDRESS}_{key}"
            )
            assert entity_id, (platform, key, [
                (row.domain, row.unique_id) for row in er.async_entries_for_config_entry(
                    er.async_get(hass), entry.entry_id)
            ])
            return entity_id

        async def use(platform, key, service, **fields):
            await hass.services.async_call(
                platform, service, {"entity_id": entity(platform, key), **fields}, blocking=True
            )

        assert written(client) == ""  # Setting up and connecting sends no command.
        return SimpleNamespace(
            client=client, act=act, use=use, entity=entity,
            runtime=entry_runtime(hass, entry.entry_id),
        )

    yield add


def expect(*ids):
    return " | ".join(VECTORS[i] for i in ids)


@pytest.mark.parametrize(
    ("name", "p", "extra"),
    [("RPLC", "P1", ()), ("RevCB_A1", "P2", ("third",))],
)
async def test_every_button_reaches_its_frame(add_bed, name, p, extra):
    """Each control of the app, pressed as an entity or action, sends the frozen frame."""
    bed = await add_bed(name, "Other")
    for control, up, down in (("back", "head-up", "head-down"), ("legs", "foot-up", "foot-down"),
                              *(("lumbar", "third-up", "third-down") for _ in extra)):
        for direction, frame in (("up", up), ("down", down)):
            with virtual_clock():
                await bed.act("hold_control", control=f"{control}_{direction}", duration=0.3)
            sent = written(bed.client).split(" | ")
            assert sent[0] == expect(f"{p}-{frame}")
            assert set(sent[1:]) == set(expect(f"{p}-motor-stop").split(" | "))
    await bed.act("stop_all")
    assert written(bed.client) == expect(f"{p}-motor-stop")
    for key, frame in (("preset_flat", "flat"), ("preset_zero_g", "zero-g"),
                       ("preset_anti_snore", "anti-snore")):
        await bed.use("button", key, "press")
        assert written(bed.client) == expect(f"{p}-{frame}")
    for slot in range(1, 5):
        await bed.act("goto_preset", preset=slot)
        assert written(bed.client) == expect(f"{p}-memory-{slot}")
        with pytest.raises(ServiceValidationError) as refused:
            await bed.act("save_preset", preset=slot)
        assert refused.value.translation_key == "button_confirmation_required"
        with pytest.raises(ServiceValidationError):
            await bed.use("button", f"program_memory_{slot}", "press")
        assert written(bed.client) == ""
        await bed.act("save_preset", preset=slot, confirmed=True)
        assert written(bed.client) == expect(f"{p}-save-{slot}")
        await bed.use("select", "controller_select_reverie_massage_wave", "select_option",
                      option=str(slot))
        assert written(bed.client) == expect(f"{p}-wave-{slot}")
    await bed.use("select", "controller_select_reverie_massage_wave", "select_option", option="off")
    assert written(bed.client) == expect(f"{p}-massage-stop")
    await bed.use("button", "massage_all_off", "press")
    assert written(bed.client) == expect(f"{p}-massage-stop")
    await bed.use("button", "purple_powerbase_full_body", "press")
    assert written(bed.client) == expect(f"{p}-full-body")


async def test_numbers_use_the_modules_own_scale(add_bed):
    bed = await add_bed("RPLC")
    await bed.use("number", "back_position", "set_value", value=50)
    await bed.use("number", "legs_position", "set_value", value=50)
    await bed.use("number", "legs_position", "set_value", value=100)
    await bed.use("number", "massage_head_intensity", "set_value", value=5)
    await bed.use("number", "massage_foot_intensity", "set_value", value=5)
    await bed.use("number", "massage_foot_intensity", "set_value", value=0)
    assert written(bed.client) == expect(
        "P1-head-pos-50", "P1-foot-pos-50", "P1-foot-pos-100", "P1-head-massage-5", "P1-foot-massage-5",
        "P1-foot-massage-0",
    )


@pytest.mark.parametrize(("name", "vector", "top", "foot"), [
    ("RevCB_E2", "P2-head-massage-5-cb", 40, 0x18), ("Rev_IOT", "P2-head-massage-5-cb", 40, 0x18),
    ("RevPLC", "P2-head-massage-5-plc", 60, 0x24), ("RevPLB", "P2-head-massage-5-plc", 60, 0x24),
])
async def test_110_values_follow_the_bluetooth_name(add_bed, name, vector, top, foot):
    bed = await add_bed(name)
    await bed.use("number", "back_position", "set_value", value=50)
    await bed.use("number", "legs_position", "set_value", value=100)
    assert written(bed.client) == expect("P2-head-pos-50", "P2-foot-pos-100")
    await bed.use("number", "massage_head_intensity", "set_value", value=5)
    await bed.use("number", "massage_foot_intensity", "set_value", value=10)
    assert written(bed.client) == f"{VECTORS[vector]} | 1060: {top:02X}"
    # The bed's own report reads back as the same level.
    bed.client.handlers[char("1060")](None, bytearray([foot]))
    state = bed.runtime.hass.states.get(bed.entity("number", "massage_foot_intensity"))
    assert float(state.state) == 6


async def test_110_light_and_power_follow_the_bed(add_bed, hass):
    bed = await add_bed("RevCB_A1")
    light = next(e for e in er.async_get(hass).entities.values() if e.domain == "light")
    assert hass.states.get(light.entity_id).attributes["supported_color_modes"] == ["onoff"]
    bed.client.values[char("10A0")] = b"\x28"
    bed.client.handlers[char("10A0")](None, bytearray(b"\x28"))
    assert hass.states.get(light.entity_id).state == "on"
    await hass.services.async_call("light", "turn_off", {"entity_id": light.entity_id}, blocking=True)
    assert written(bed.client) == expect("P2-light-off")
    await hass.services.async_call("light", "turn_on", {"entity_id": light.entity_id}, blocking=True)
    assert written(bed.client) == expect("P2-light-on-default")
    power = er.async_get(hass).async_get(
        bed.entity("binary_sensor", "purple_powerbase_mains_power")
    )
    assert power.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert bed.runtime.controller_state[MAINS_POWER] is True
    bed.client.handlers[char("10B0")](None, bytearray(b"\x00"))
    assert bed.runtime.controller_state[MAINS_POWER] is False


async def test_108_light_toggle_and_reports(add_bed, hass):
    bed = await add_bed("Reverie")
    button = next(
        e for e in er.async_get(hass).entities.values()
        if e.domain == "button" and "light" in e.unique_id
    )
    await hass.services.async_call("button", "press", {"entity_id": button.entity_id}, blocking=True)
    assert written(bed.client) == expect("P1-light")
    notify = bed.client.handlers[DATA_108]

    def shown():
        return tuple(
            float(hass.states.get(bed.entity("number", key)).state)
            for key in ("back_position", "massage_foot_intensity")
        )

    notify(None, bytearray.fromhex("550028320305000000"))
    assert shown() == (0x28, 5)
    notify(None, bytearray.fromhex("0032280402000000"))  # The old module's 8 bytes.
    assert shown() == (0x32, 2)
    notify(None, bytearray.fromhex("000011110101000000"))  # No header.
    notify(None, bytearray(10))
    assert shown() == (0x32, 2)


async def test_new_108_module_ignores_the_short_report(add_bed, hass):
    bed = await add_bed("RPLC_115")
    bed.client.handlers[DATA_108](None, bytearray.fromhex("0032280402000000"))
    assert hass.states.get(bed.entity("number", "back_position")).state == "unknown"


async def test_tilt_base_goes_to_positions(add_bed):
    bed = await add_bed("RevCB_C1", "R650")
    for key, frame in (("preset_flat", "flat"), ("preset_zero_g", "zero-g"),
                       ("preset_anti_snore", "anti-snore")):
        await bed.use("button", key, "press")
        assert written(bed.client) == expect(f"P2-tilt-{frame}")
    await bed.use("number", "controller_number_reverie_body_tilt", "set_value", value=0)
    assert written(bed.client) == expect("P2-third-pos-36")


async def test_110_comfort_setting_is_one_write(add_bed):
    bed = await add_bed("RevCB_A1", "8T")
    comfort = {"head_position": 40, "foot_position": 30, "lumbar_position": 20,
               "head_massage": 3, "foot_massage": 2}
    await bed.act("reverie_set_comfort", comfort=comfort)
    assert written(bed.client) == expect("P2-comfort")
    for wrong, key in (
        ({**comfort, "head_position": 101}, "alarm_value_out_of_range"),
        ({**comfort, "head_massage": 11}, "alarm_value_out_of_range"),
        ({**comfort, "lumbar_position": -1}, "alarm_value_out_of_range"),
        ({"head_position": 40}, "purple_powerbase_comfort_incomplete"),
        ({**comfort, "timer_byte": 1}, "purple_powerbase_comfort_option"),
    ):
        with pytest.raises(ServiceValidationError) as refused:
            await bed.act("reverie_set_comfort", comfort=wrong)
        assert refused.value.translation_key == key
    assert written(bed.client) == ""


async def test_simple_base_refuses_comfort_and_routines(add_bed):
    bed = await add_bed("RevCB_A1", "3E")
    comfort = {"head_position": 1, "foot_position": 1}
    for action, fields in (
        ("reverie_set_comfort", {"comfort": comfort}),
        ("reverie_run_routine", {"steps": [{"duration_minutes": 1, "comfort": comfort}]}),
    ):
        with pytest.raises(ServiceValidationError) as refused:
            await bed.act(action, **fields)
        assert refused.value.translation_key == "purple_powerbase_comfort_none"


@pytest.mark.parametrize(("module", "firmware", "flat"), [
    ("108", None, None),
    ("110", b"\x00\x01", None),
    ("110", b"\x03\x01", "P2-tilt-flat"),
])
async def test_one_side_at_a_time_pair(
    hass, monkeypatch, enable_custom_integrations, mock_coordinator_connected,
    mock_establish_connection, module, firmware, flat,
):
    """A setting sent over time needs a link that stays; one write does not."""
    addresses = (ADDRESS, "AA:BB:CC:DD:EE:22")
    name = "RPLC" if module == "108" else "RevCB_A1"
    clients = {address: bed_client(module, firmware=firmware) for address in addresses}
    data = build_pair_entry_data(
        *[await setup_data(hass, "R650", address) for address in addresses], name="King"
    )
    monkeypatch.setattr(
        "custom_components.adjustable_bed.paired_coordinator.DEFAULT_PAIR_CONNECTION_MODE",
        const.PAIR_CONNECTION_MODE_SEQUENTIAL,
    )

    def connect(_cls, device, *_args, **_kwargs):
        clients[device.address].is_connected = True
        return clients[device.address]

    mock_establish_connection.side_effect = connect
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.select_adapter",
        AsyncMock(side_effect=lambda _ha, address, *_a, **_k: AdapterSelectionResult(
            BLEDevice(address, name, {}), "local", -55, True, ["local"]
        )),
    )
    entry = MockConfigEntry(domain=const.DOMAIN, data=data, version=5, minor_version=14)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    pair = entry_runtime(hass, entry.entry_id)
    device = next(
        d for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        if d.via_device_id is None
    )
    comfort = {"head_position": 0, "foot_position": 0, "head_massage": 0, "foot_massage": 0}
    if module == "110":
        comfort["lumbar_position"] = 0

    async def flatten():
        await pair.async_execute_controller_command(lambda c: c.preset_flat())

    async def set_comfort():
        await hass.services.async_call(
            const.DOMAIN, "reverie_set_comfort",
            {"device_id": device.id, "comfort": comfort}, blocking=True,
        )

    for action in (flatten, set_comfort):
        if flat is None:
            with pytest.raises(HomeAssistantError) as refused:
                await action()
            assert "stay connected" in str(refused.value)
            assert [written(client) for client in clients.values()] == ["", ""]
        else:
            await action()
            assert [written(client) for client in clients.values()] == [expect(flat)] * 2
    assert await hass.config_entries.async_unload(entry.entry_id)


async def run_for(clock, seconds):
    """Let the phone-timed rest of a comfort setting run and note when each frame went out."""
    start = clock.elapsed
    while clock.elapsed - start < seconds:
        await asyncio.sleep(0.1)


def timed(client, clock):
    """Record (seconds, frame) of every write from now on."""
    rows, start = [], clock.elapsed

    async def write(uuid, data, **_kwargs):
        uuid = getattr(uuid, "uuid", uuid)
        prefix = "" if uuid == DATA_108 else f"{uuid[4:8].upper()}: "
        rows.append((round(clock.elapsed - start, 1), prefix + bytes(data).hex(" ").upper()))

    client.write_gatt_char.side_effect = write
    return rows


async def test_108_comfort_setting_is_timed_like_the_app(add_bed):
    bed = await add_bed("RPLC")
    bed.client.handlers[DATA_108](None, bytearray.fromhex("550000000000000000"))
    with virtual_clock() as clock:
        rows = timed(bed.client, clock)
        await bed.act("reverie_set_comfort", comfort={
            "head_position": 40, "foot_position": 30, "head_massage": 3, "foot_massage": 2})
        await run_for(clock, 30)
        # head 40/75 * 26 = 13.9 s, foot 30/80 * 18 = 6.8 s
        assert rows == [(0.0, "55 51 28 2C"), (14.9, "55 52 1E 19"), (22.1, "55 53 03 05"),
                        (22.6, "55 54 02 03")]
        # An axis already there is left out, and Stop ends the rest.
        bed.client.handlers[DATA_108](None, bytearray.fromhex("550028000000000000"))
        rows.clear()
        await bed.act("reverie_set_comfort", comfort={
            "head_position": 40, "foot_position": 30, "head_massage": 0, "foot_massage": 0})
        await run_for(clock, 2)
        await bed.act("stop_all")
        await run_for(clock, 30)
        assert [frame for _, frame in rows] == ["55 52 1E 19", "55 FF AA"]
        # So does moving the bed by hand.
        rows.clear()
        await bed.act("reverie_set_comfort", comfort={
            "head_position": 10, "foot_position": 30, "head_massage": 0, "foot_massage": 0})
        await bed.act("goto_preset", preset=1)
        await run_for(clock, 40)
        assert [frame for _, frame in rows] == ["55 51 0A 0E", "55 11 44"]


@pytest.mark.parametrize("stopped", [False, True])
async def test_a_part_that_waits_is_not_lost(add_bed, stopped):
    """Commands that replace each other in front of a due part must not swallow it."""
    bed = await add_bed("RPLC")
    bed.client.handlers[DATA_108](None, bytearray.fromhex("550000000000000000"))
    with virtual_clock() as clock:
        rows = []

        async def slow_write(_uuid, data, **_kwargs):
            rows.append(bytes(data).hex(" ").upper())
            await asyncio.sleep(0.2)

        bed.client.write_gatt_char.side_effect = slow_write
        began = clock.elapsed
        await bed.act("reverie_set_comfort", comfort={
            "head_position": 40, "foot_position": 30, "head_massage": 3, "foot_massage": 2})
        while clock.elapsed - began < 14.7:  # The legs are due after 14.87 s.
            await asyncio.sleep(0.01)

        async def later(delay, action):
            await asyncio.sleep(delay)
            await action

        levels = [
            later(0.08 + index / 8, bed.use(
                "number", "massage_head_intensity", "set_value", value=index + 1))
            for index in range(2 if stopped else 4)
        ]
        stop = [later(0.24, bed.act("stop_all"))] if stopped else []
        await asyncio.gather(*levels, *stop)
        await run_for(clock, 30)
        assert bed.runtime._command_connection_holds == 0
    if stopped:
        assert rows[-1] == "55 FF AA" and "55 52 1E 19" not in rows
    else:
        assert "55 52 1E 19" in rows[2:]
        assert rows[-2:] == ["55 53 03 05", "55 54 02 03"]


async def test_108_tilt_base_flat_is_a_timed_setting(add_bed):
    bed = await add_bed("RPLC", "R650")
    bed.client.handlers[DATA_108](None, bytearray.fromhex("550020470000000000"))
    with virtual_clock() as clock:
        rows = timed(bed.client, clock)
        await bed.use("button", "preset_flat", "press")
        await run_for(clock, 40)
    assert [frame for _, frame in rows] == [
        "55 51 00 04", "55 52 00 07", "55 53 00 06", "55 54 00 01",
    ]


async def test_108_tilt_base_takes_no_tilt_position(add_bed, frozen_now):
    bed = await add_bed("RPLC", "R650")
    comfort = {"head_position": 0, "foot_position": 0, "head_massage": 0, "foot_massage": 0}
    with pytest.raises(ServiceValidationError):
        await bed.act("reverie_set_comfort", comfort={**comfort, "lumbar_position": 0})
    await bed.act("reverie_set_comfort", comfort=comfort)
    assert written(bed.client) == expect("P1-head-pos-0")
    await bed.act("set_alarm", enabled=True, time="07:00:00", head_position=0, foot_position=0)
    assert len(written(bed.client).split(" | ")) == 4


async def test_firmware_1_0_sends_each_part_on_its_own(add_bed):
    bed = await add_bed("RevCB_A1", "8T", firmware=b"\x00\x01")
    for axis in ("1041", "1042"):
        bed.client.handlers[char(axis)](None, bytearray(b"\0"))
    with virtual_clock() as clock:
        rows = timed(bed.client, clock)
        await bed.act("reverie_set_comfort", comfort={
            "head_position": 30, "foot_position": 40, "lumbar_position": 20,
            "head_massage": 3, "foot_massage": 2})
        await run_for(clock, 25)
        first = rows.copy()
        rows.clear()
        # Two parts due at the same moment both go out.
        await bed.act("reverie_set_comfort", comfort={
            "head_position": 30, "foot_position": 0, "lumbar_position": 20,
            "head_massage": 3, "foot_massage": 2})
        await run_for(clock, 15)
        assert sorted(row for row in rows if row[0] > 33.5) == [(34.0, "1040: 14"), (34.0, "1042: 00")]
    assert first == [(0.0, "1041: 1E"), (9.0, "1042: 28"), (18.0, "1061: 0C"), (18.2, "1060: 08"),
                    (19.0, "1040: 14")]


@pytest.mark.parametrize(("name", "first", "second"), [
    ("RPLC", "55 51 19 1D", "55 51 00 04"),
    ("RevCB_A1", "10D0: 00 19 00 00 00 00 00 00 00 00", "10D0: 00 00 00 00 00 00 00 00 00 00"),
])
async def test_routine_runs_its_steps_from_home_assistant(add_bed, hass, name, first, second):
    bed = await add_bed(name, "Skye 500")
    step = {"head_position": 0, "foot_position": 0, "head_massage": 0, "foot_massage": 0}
    later = MagicMock()
    with patch.object(hass.loop, "call_later", later):
        await bed.act("reverie_run_routine", steps=[
            {"duration_minutes": 5, "comfort": {**step, "head_position": 25}},
            {"duration_minutes": 1, "comfort": step},
        ])
    assert written(bed.client).startswith(first)
    [(_, callback, *args)] = [c.args for c in later.call_args_list if c.args[0] == 300]
    callback(*args)
    await asyncio.sleep(0.05)
    assert written(bed.client).startswith(second)
    await bed.act("stop_all")


NOW = datetime(2026, 12, 27, 5, 57, 55, tzinfo=ZoneInfo("UTC"))  # 3725 s before 07:00


@pytest.fixture
def frozen_now():
    with (
        patch("custom_components.adjustable_bed.services.dt_util.now", return_value=NOW),
        patch("custom_components.adjustable_bed.beds.reverie.purple.dt_util.now", return_value=NOW),
    ):
        yield


async def test_108_stores_one_alarm_and_cannot_clear_it(add_bed, frozen_now):
    bed = await add_bed("RPLC")
    bed.client.handlers[DATA_108](None, bytearray.fromhex("550000000000000000"))
    alarm = {"enabled": True, "time": "07:00:00", "head_position": 40, "foot_position": 30,
             "head_massage_level": 3, "foot_massage_level": 2}
    await bed.act("set_alarm", **alarm)
    assert written(bed.client) == expect("P1-alarm")
    for wrong, key in (
        ({"enabled": False}, "purple_powerbase_alarm_no_off"),
        ({**alarm, "slot": 2}, "alarm_option_not_supported"),
        ({**alarm, "lumbar_position": 5}, "alarm_option_not_supported"),
        ({"enabled": True, "time": "07:00:00"}, "purple_powerbase_alarm_positions"),
    ):
        with pytest.raises(ServiceValidationError) as refused:
            await bed.act("set_alarm", **wrong)
        assert refused.value.translation_key == key
    assert written(bed.client) == ""


async def test_110_stores_alarms_by_number_and_clears_them_together(add_bed, frozen_now):
    bed = await add_bed("RevCB_A1", "8T")
    alarm = {"enabled": True, "time": "07:00:00", "head_position": 40, "foot_position": 30,
             "lumbar_position": 20, "head_massage_level": 3, "foot_massage_level": 2}
    await bed.act("set_alarm", **alarm)
    assert written(bed.client) == expect("P2-alarm")
    await bed.act("set_alarm", **alarm, slot=2)
    # Alarm 2 fills the slot the app gives its second alarm.
    assert written(bed.client) == " | ".join(VECTORS["P2-alarm-routine"].split(" | ")[:2])
    with pytest.raises(ServiceValidationError) as refused:
        await bed.act("set_alarm", enabled=False, slot=1)
    assert refused.value.translation_key == "purple_powerbase_alarm_clears_all"
    await bed.act("set_alarm", enabled=False)
    assert written(bed.client) == expect("P2-alarm-delete")
    await bed.act("set_alarm", enabled=True, time="07:00:00", head_position=0, foot_position=0,
                  slot=app.ALARM_SLOTS)
    assert written(bed.client).startswith("10D0: FF 00 00 00")


@pytest.mark.parametrize(("name", "base"), [("Reverie", "9T"), ("RevCB_A1", "3E")])
async def test_bed_without_stored_alarms_says_so(add_bed, name, base):
    bed = await add_bed(name, base)
    with pytest.raises(ServiceValidationError) as refused:
        await bed.act("set_alarm", enabled=True, time="07:00:00", head_position=0, foot_position=0)
    assert refused.value.translation_key == "alarm_not_supported"


async def test_tilt_alarm_defaults_to_level(add_bed, frozen_now):
    bed = await add_bed("RevCB_A1", "R650")
    alarm = {"enabled": True, "time": "07:00:00", "head_position": 0, "foot_position": 0}
    await bed.act("set_alarm", **alarm)
    await bed.act("set_alarm", **alarm, lumbar_position=-100)
    third = [row.split()[4] for row in written(bed.client).split(" | ") if row.startswith("10D0")]
    assert third == ["24", "00"]


@pytest.mark.parametrize("name", ["RPLC", "RevCB_A1"])
async def test_identify_vibrates_and_lights_the_bed_for_two_seconds(add_bed, name, hass):
    bed = await add_bed(name)
    entity = bed.entity("button", "purple_powerbase_identify")
    row = er.async_get(hass).async_get(entity)
    assert row.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    with virtual_clock() as clock:
        rows = timed(bed.client, clock)
        await bed.runtime.async_execute_controller_command(lambda c: c._identify())
    assert rows == ([
        (0.0, "55 54 01 00"), (0.0, "55 5B 0E"), (2.0, "55 35 60"), (2.0, "55 5B 0E"),
    ] if name == "RPLC" else [
        (0.0, "1060: 04"), (0.0, "10A0: 64"), (2.0, "1060: 00"), (2.0, "1061: 00"),
        (2.0, "10A0: 00"),
    ])


async def test_release_and_test_are_finished_when_stop_arrives(add_bed):
    bed = await add_bed("RPLC")
    with virtual_clock() as clock:
        rows = timed(bed.client, clock)
        press = asyncio.create_task(
            bed.runtime.async_execute_controller_command(lambda c: c._identify())
        )
        await run_for(clock, 0.5)
        await bed.act("stop_all")
        await press
    assert [frame for _, frame in rows] == [
        "55 54 01 00", "55 5B 0E", "55 35 60", "55 5B 0E", "55 FF AA",
    ]


async def controls(base, module, name=None):
    client = bed_client(module)
    coordinator = MagicMock(
        client=client, controller_state={}, cancel_command=asyncio.Event(),
        entry=SimpleNamespace(data={}),
    )
    coordinator.hass.async_add_import_executor_job = AsyncMock(side_effect=lambda f, *a: f(*a))
    return await create_controller(
        coordinator, APP, base, client, name or ("RPLC" if module == "108" else "RevPLC")
    )


THIRD = {"8T": "lumbar", "9T": "lumbar", "R550L": "lumbar", "Other": "lumbar", "R650": "tilt",
         "7HT": "pillow", "R450HT": "pillow", "Skye 800": "pillow"}
PLAIN = {"3E", "3E Low Pro", "3EW", "3EM", "O300", "O350LP"}
NO_MASSAGE = PLAIN | {"3ET", "3EMT", "O300T", "R350LP", "Skye 300"}


@pytest.mark.parametrize("module", ["108", "110"])
@pytest.mark.parametrize("base", app.BASES)
async def test_each_base_shows_the_controls_the_app_shows(base, module):
    controller = await controls(base, module)
    motors = ["back", "legs"]
    if module == "110" and base in THIRD:
        motors.append(THIRD[base])
    assert [spec.key for spec in controller.motor_control_specs] == motors
    assert controller.supports_preset_flat and controller.supports_lights
    full = base not in PLAIN
    assert controller.supports_preset_zero_g is controller.supports_preset_anti_snore is full
    assert controller.memory_slot_count == (4 if full else 0)
    assert bool(controller.position_number_specs) is full
    assert (controller.alarm_capability is not None) is full
    massage = base not in NO_MASSAGE
    assert controller.supports_massage is massage
    assert any("full_body" in s.key for s in controller.controller_button_specs) is massage
    assert (controller.alarm_capability.massage_levels if full else 0) == (10 if massage else 0)
    assert len(app.BASES) == 35


async def test_third_motor_follows_the_module(add_bed):
    """A module without the third motor connects and offers no control for it."""
    bed = await add_bed("RevCB_A1", "Other", third_motor=False)
    assert [s.key for s in bed.runtime.controller.motor_control_specs] == ["back", "legs"]
    await bed.act("stop_all")
    assert written(bed.client) == "1021: 00 | 1022: 00"


async def test_wrong_device_is_refused():
    client = bed_client("108")
    client.services[0].uuid = "0000fff0-0000-1000-8000-00805f9b34fb"
    coordinator = MagicMock(client=client, controller_state={}, entry=SimpleNamespace(data={}))
    coordinator.hass.async_add_import_executor_job = AsyncMock(side_effect=lambda f, *a: f(*a))
    with pytest.raises(HomeAssistantError) as refused:
        await create_controller(coordinator, APP, "4M", client, "RPLC")
    assert refused.value.translation_key == "purple_powerbase_receiver"


@pytest.mark.parametrize("name", [*app.RECEIVERS, "Purple", None])
def test_new_bed_is_offered_the_app(name):
    service = SERVICE_108 if name in ("Reverie", "RPLC", "RPLC_115") else SERVICE_110
    route = const.BED_TYPE_REVERIE if service == SERVICE_108 else const.BED_TYPE_REVERIE_NIGHTSTAND
    info = _make_service_info(name=name or ADDRESS, service_uuids=[service])
    result = detect_new_bed(info)
    assert result.bed_type == route
    # The app connects to its exact names only, so another name settles the question.
    assert (APP in (result.ambiguous_types or ())) is (name != "Purple")
    # Only a new bed is asked: a bed already set up keeps its app, whichever it is.
    assert APP not in (detect_bed_type_detailed(info).ambiguous_types or ())
    assert _confident_auto_detect(result) == route
    for bed_type, variant in ((route, "4M"), (APP, "Purple Power Base")):
        assert recommend_profile(
            {const.CONF_BED_TYPE: bed_type, const.CONF_PROTOCOL_VARIANT: variant}, info, {}
        ) is None
    # The exact name is enough when the bed does not advertise its service.
    bare = detect_new_bed(_make_service_info(name=name or ADDRESS, service_uuids=[]))
    assert (APP in (bare.bed_type, *(bare.ambiguous_types or ()))) is (name in app.RECEIVERS)


def test_owners_find_the_app_by_any_of_its_names():
    for search in ("Purple Powerbase", "Purple", "Purple Power Base"):
        rows = [row["value"] for row in get_bed_type_options() if search in row["label"]]
        assert APP in rows
        assert not any(value.startswith("reverie") for value in rows)


@pytest.mark.parametrize(("name", "asks"), [("RevCB_A1", True), ("R450", False)])
async def test_discovered_bed_asks_which_app(
    hass, enable_custom_integrations, mock_bluetooth_service_info, name, asks
):
    info = mock_bluetooth_service_info
    info.name, info.service_uuids = name, [SERVICE_110]
    result = await hass.config_entries.flow.async_init(
        const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
    )
    assert result["step_id"] == ("bluetooth_disambiguate" if asks else "bluetooth_confirm")
    if not asks:
        hass.config_entries.flow.async_abort(result["flow_id"])
        return
    choices = options_of(form_fields(result["data_schema"])["bed_type_choice"])
    assert {const.BED_TYPE_REVERIE_NIGHTSTAND, APP} <= set(choices)
    hass.config_entries.flow.async_abort(result["flow_id"])


async def sends(base, module, name, *calls):
    """Return what the bed's controller writes for these calls, in the report's notation."""
    controller = await controls(base, module, name)
    controller._ble_lock = asyncio.Lock()
    for method, *args in calls:
        await getattr(controller, method)(*args)
    return written(controller.client)


async def test_calculated_vectors():
    """The frozen frames a value or step makes, past what the sliders alone reach."""
    set_position, up = "set_motor_position", "massage_head_up"
    assert await sends("4M", "108", "RPLC", (set_position, "back", 120)) == expect("P1-head-pos-120")
    assert await sends("4M", "110", "Rev_IOT", (set_position, "legs", 130)) == expect("P2-foot-pos-100")
    assert await sends("4M", "110", "RevPLB", ("set_massage_intensity", "foot", 10)) == expect(
        "P2-foot-massage-10-plc")
    steps = await sends("4M", "110", "RevCB_A1", ("set_massage_intensity", "head", 5), (up,))
    assert steps.split(" | ")[1] == expect("P2-head-massage-step-up")
    steps = await sends("4M", "110", "RevPLC", ("massage_foot_down",))
    assert steps == expect("P2-foot-massage-step-down")
