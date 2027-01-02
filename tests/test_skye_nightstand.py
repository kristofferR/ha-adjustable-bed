"""Skye Nightstand 1.19 (1), iPhone. Exercise HA setup, controls and literal BLE traffic."""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.adapter import AdapterSelectionResult
from custom_components.adjustable_bed.beds.reverie.skye import LAYOUT, MOVING, select_receiver
from custom_components.adjustable_bed.codec import reverie as codec
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profiles import skye_nightstand as app
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.form_helpers import form_fields, options_of, start_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_detection import _make_service_info
from tests.test_purple_powerbase import (
    ADDRESS,
    DATA_108,
    FIRMWARE,
    SERVICE_108,
    SERVICE_110,
    Services,
    char,
    run_for,
    timed,
    written,
)

APP = const.BED_TYPE_SKYE_NIGHTSTAND
FIXTURES = Path(__file__).parent / "fixtures"
V = json.loads((FIXTURES / "skye_nightstand.json").read_text())
LAYOUTS = json.loads((FIXTURES / "wire_inputs/reverie.json").read_text())["layouts"]
P1 = ("Reverie", "RPLC", "RPLC_115")
P2 = ("RevPLB", "RevPLC")
NOW = datetime(2027, 1, 4, 5, 57, 57, tzinfo=UTC)


def frames(n):
    return V[f"V{n:03}"]["frames"]


def payloads(client):
    return [row.split(": ")[-1] for row in written(client).split(" | ") if row]


@pytest.mark.parametrize(
    "key",
    [key for key, case in V.items() if case["inputs"].get("kind") in ("raw", "level", "step")],
)
def test_110_control_bytes(key):
    inputs = V[key]["inputs"]
    if inputs["kind"] == "step":
        value = app.step(inputs["current"], up=inputs["up"])
        assert value is not None
    elif inputs["kind"] == "level":
        value = inputs["level"] * app.DIRECT.massage_step
    else:
        value = inputs["value"]
    assert [codec.control_byte(value)] == [bytes.fromhex(f) for f in V[key]["frames"]]


def receiver(name, *, layout=0, firmware=b"\x03\x01", omit=(), read_only=(), third=0):
    sid = APP + (":108" if name in P1 else "")
    services = Services()
    for handle, (uuid, channels) in enumerate(LAYOUTS[sid]["services"].items(), 1):
        services.append(
            SimpleNamespace(
                uuid=uuid,
                handle=handle,
                characteristics=[
                    SimpleNamespace(
                        uuid=c,
                        handle=handle * 100 + i,
                        properties=["read", "notify"] if c[4:8] in read_only else ["read", "write", "notify"],
                        descriptors=[],
                    )
                    for i, c in enumerate(channels)
                    if c[4:8] not in omit
                ],
            )
        )
    client = MagicMock(spec=BleakClient, address=ADDRESS, is_connected=True, mtu_size=100)
    client.services = services
    client.handlers = {}
    client.values = {FIRMWARE: firmware, char("10e0"): bytes((0, 0, layout)), char("1040"): bytes([third])}

    async def subscribe(uuid, callback, **_kwargs):
        client.handlers[uuid] = callback

    async def write(dest, data, **_kwargs):
        uuid = getattr(dest, "uuid", dest)
        if uuid == DATA_108:
            return
        if uuid == char("10e0"):
            if len(data) == 4:
                client.values[uuid] = data
            else:
                client.handlers[uuid](None, bytearray(client.values[uuid]))
        elif uuid[4:8] in ("10a0", "1060", "1061"):
            client.values[uuid] = data
            client.handlers[uuid](None, bytearray(data))

    client.start_notify.side_effect = subscribe
    client.write_gatt_char.side_effect = write
    client.read_gatt_char.side_effect = lambda uuid, **_: bytearray(client.values.get(uuid, b"\0"))
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    return client


async def setup_data(hass, panel, address=ADDRESS):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": SOURCE_USER}
    flow._async_transport_note = AsyncMock(return_value="")
    form = await start_new_bed(flow, "typed", APP, address=address)
    assert form["step_id"] == "profile_questions"
    fields = form_fields(form["data_schema"])
    assert set(options_of(fields[const.CONF_PROTOCOL_VARIANT])) == {"controller", "view"}
    with patch.object(flow, "_verification_possible", return_value=False):
        result = await flow.async_step_profile_questions(
            {
                const.CONF_PROTOCOL_VARIANT: panel,
                const.CONF_DISABLE_ANGLE_SENSING: False,
            }
        )
        if result["type"] is FlowResultType.FORM:
            result = await flow.async_step_finish_settings({})
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    return result["data"]


@pytest.fixture
def add_skye(
    hass,
    monkeypatch,
    enable_custom_integrations,
    mock_coordinator_connected,
    mock_establish_connection,
):
    async def add(name, panel="controller", **options):
        client = receiver(name, **options)
        data = await setup_data(hass, panel)

        async def connect(*args, **kwargs):
            client.is_connected = True
            return client

        mock_establish_connection.side_effect = connect
        monkeypatch.setattr(
            "custom_components.adjustable_bed.coordinator_connection.select_adapter",
            AsyncMock(
                return_value=AdapterSelectionResult(
                    BLEDevice(ADDRESS, name, {}), "local", -55, True, ["local"]
                )
            ),
        )
        entry = MockConfigEntry(domain=const.DOMAIN, data=data, version=5, minor_version=14)
        entry.add_to_hass(hass)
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
            assert entity_id, (
                platform,
                key,
                [
                    e.unique_id
                    for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
                    if e.domain == platform
                ],
            )
            return entity_id

        async def use(platform, key, service, **fields):
            await hass.services.async_call(
                platform, service, {"entity_id": entity(platform, key), **fields}, blocking=True
            )

        assert written(client) == ("10E0: 00 0A" if name in P2 else "")
        runtime = entry_runtime(hass, entry.entry_id)
        assert runtime.controller is not None
        assert name not in str(runtime.controller.protocol_diagnostics)
        return SimpleNamespace(client=client, act=act, use=use, entity=entity, runtime=runtime)

    return add


@pytest.mark.parametrize("name", P1 + P2)
async def test_app_choice(hass, enable_custom_integrations, mock_bluetooth_service_info, name):
    info = mock_bluetooth_service_info
    info.name, info.service_uuids = name, [SERVICE_108 if name in P1 else SERVICE_110]
    result = await hass.config_entries.flow.async_init(
        const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
    )
    assert result["step_id"] == "bluetooth_disambiguate"
    choices = options_of(form_fields(result["data_schema"])["bed_type_choice"])
    assert {APP, const.BED_TYPE_PURPLE_POWERBASE} <= set(choices)
    hass.config_entries.flow.async_abort(result["flow_id"])
    assert APP in detect_new_bed(_make_service_info(name=name, service_uuids=[])).ambiguous_types
    for other in (name.lower(), name + "x", "DfuTarg"):
        assert APP not in (
            detect_new_bed(_make_service_info(name=other, service_uuids=[])).ambiguous_types or ()
        )


@pytest.mark.parametrize(
    ("name", "layout"),
    [
        *((name, None) for name in P1),
        *((name, layout) for name in P2 for layout in range(3)),
    ],
)
@pytest.mark.parametrize("panel", ["controller", "view"])
async def test_controls(add_skye, name, layout, panel):
    bed = await add_skye(name, panel, layout=layout or 0)
    direct = name in P2
    ctl = bed.runtime.controller
    assert ctl.memory_slot_count == 0
    assert not ctl.supports_memory_programming
    axes = [("back", 7, 27), ("legs", 11, 32)]
    if direct:
        third = ("lumbar", "pillow", "tilt")[layout]
        assert bed.runtime.controller_state[LAYOUT] == third
        axes.append((third, 23, 38))
    for index, (axis, movement, target) in enumerate(axes):
        for direction, offset in (("up", 0), ("down", 1)):
            with virtual_clock():
                await bed.act("hold_control", control=f"{axis}_{direction}", duration=0.3)
            if direct:
                assert (
                    written(bed.client)
                    == f"{('1021', '1022', '1020')[index]}: 0{offset + 1} | 1021: 00 | 1022: 00 | 1020: 00"
                )
            else:
                assert payloads(bed.client) == frames(movement + 2 * offset) + frames(25)
        await bed.use("number", f"{axis}_position", "set_value", value=37)
        assert payloads(bed.client) == frames(target + (3 if direct and index < 2 else 0))
    for key, n in (("preset_flat", 3), ("preset_zero_g", 1), ("preset_anti_snore", 5)):
        await bed.use("button", key, "press")
        assert payloads(bed.client) == frames(n + direct)
    status = frames(70) if direct else []
    for zone, n in (("head", 40), ("foot", 49)):
        await bed.use("number", f"massage_{zone}_intensity", "set_value", value=5)
        assert payloads(bed.client) == frames(n + 3 * direct) + (
            status if panel == "controller" else []
        )
        await bed.use("button", f"massage_{zone}_down", "press")
        assert payloads(bed.client) == (
            frames(n + 8) if direct else [("55 53 04 02" if zone == "head" else "55 54 04 05")]
        )
    if not direct:
        await bed.use("button", "toggle_light", "press")
        assert payloads(bed.client) == frames(62)
    else:
        await bed.act("reverie_set_comfort", comfort=comfort(25, 10, 4, 5, 3))
        assert payloads(bed.client) == frames(73)
    for wave in range(1, 5):
        await bed.use(
            "select", "controller_select_reverie_massage_wave", "select_option", option=str(wave)
        )
        assert payloads(bed.client) == frames(13 + wave * 2 + direct) + status
    await bed.use("button", "skye_full_body", "press")
    assert payloads(bed.client) == frames(58 + direct) + status
    await bed.use("button", "massage_all_off", "press")
    assert payloads(bed.client) == (frames(61) * 2 + status if direct else frames(60))


def report(client, n):
    data = V[f"V{n:03}"]
    key = data["inputs"]["decode"]
    uuid = DATA_108 if key in ("old", "new") else FIRMWARE if key == "1534" else char(key.lower())
    client.handlers[uuid](None, bytearray.fromhex(data["frames"][0]))


@pytest.mark.parametrize("n", [108, 109, 110, 112])
async def test_massage_hold(add_skye, n):
    info = V[f"V{n}"]["inputs"]
    bed = await add_skye("RevPLC" if n == 112 else "RPLC", info["view"])
    zone = "head" if n == 108 else "foot"
    if info["slider"]:
        await bed.use(
            "number", f"massage_{zone}_intensity", "set_value", value=round(10 * info["slider"])
        )
        written(bed.client)
    direction = "up" if info["sign"] > 0 else "down"
    with virtual_clock():
        await bed.act(
            "hold_control", control=f"massage_{zone}_{direction}", duration=info["end_ms"] / 1000
        )
    assert payloads(bed.client) == frames(n)


@pytest.mark.parametrize("name", P1)
async def test_108_status_and_identify(add_skye, name):
    bed = await add_skye(name)
    report(bed.client, 86)
    if name == "Reverie":
        assert bed.runtime.position_data["back"] == 9
    else:
        assert "back" not in bed.runtime.position_data
    report(bed.client, 87 if name == "Reverie" else 88)
    assert bed.runtime.position_data["legs"] == 13
    assert bed.runtime.controller_state[MOVING] is False
    bed.client.handlers[DATA_108](None, bytearray.fromhex("55000a0d0203000000"))
    assert bed.runtime.controller_state[MOVING] is True
    with virtual_clock() as clock:
        rows = timed(bed.client, clock)
        await bed.runtime.async_execute_controller_command(lambda c: c._identify())
        assert rows == list(zip([0, 0, 2, 2], frames(103), strict=True))


async def test_110_status_and_layout_confirmation(add_skye, hass):
    bed = await add_skye("RevPLB")
    ctl = bed.runtime.controller
    assert set(bed.client.handlers) == {c.uuid for c in ctl.channels}
    assert {call.args[0] for call in bed.client.read_gatt_char.await_args_list} == set(
        bed.client.handlers
    ) - {char("10e0")}
    for n in (90, 89, 91, 92, 93, 94, 95, 96, 97, 98, 99, 100):
        report(bed.client, n)
    assert ctl.protocol_diagnostics["firmware"] == (1, 3)
    assert bed.runtime.controller_state[LAYOUT] == "lumbar"
    assert all(bed.runtime.position_data[a] == 30 for a in ("back", "legs", "lumbar"))
    assert bed.runtime.controller_state[MOVING]
    await hass.async_block_till_done()
    for key, n in (("skye_pillow", 72), ("skye_lumbar", 71)):
        with pytest.raises(HomeAssistantError):
            await bed.use("button", key, "press")
        assert not written(bed.client)
        with virtual_clock():
            await hass.services.async_call(
                const.DOMAIN,
                "press_confirmed",
                {"entity_id": bed.entity("button", key), "confirmed": True},
                blocking=True,
            )
        assert payloads(bed.client) == frames(n) + frames(70)
        assert ctl.model.third_motor == key.removeprefix("skye_")


@pytest.mark.parametrize(("layout", "axis"), [(1, "pillow"), (2, "tilt")])
async def test_position_before_layout_reaches_active_axis(add_skye, layout, axis):
    bed = await add_skye("RevPLB", layout=layout, third=37)
    assert bed.runtime.position_data.get(axis) == 37


async def test_layout_change_during_hold_still_stops_all_motors(add_skye):
    bed = await add_skye("RevPLC")
    with virtual_clock() as clock:
        press = asyncio.create_task(bed.act("hold_control", control="lumbar_up", duration=0.3))
        await run_for(clock, 0.1)
        bed.client.handlers[char("10e0")](None, bytearray([0, 0, 1]))
        await press
    assert written(bed.client) == "1020: 01 | 1021: 00 | 1022: 00 | 1020: 00"


async def test_partial_roles(add_skye):
    bed = await add_skye("RevPLC", omit=("1020", "1061", "1080", "10d0"))
    c = bed.runtime.controller
    assert c.model.third_motor == "lumbar"
    assert "lumbar_position" in {s.key for s in c.position_number_specs}
    assert "lumbar_up" not in c.held_control_options
    assert not c.supports_head_massage_intensity_step_control
    assert not c.supports_preset_flat and c.alarm_capability is None
    assert not c.controller_select_specs
    assert "skye_full_body" not in {s.key for s in c.controller_button_specs}


async def test_light_ramp(add_skye, hass):
    bed = await add_skye("RevPLC")
    [light] = [e.entity_id for e in er.async_get(hass).entities.values() if e.domain == "light"]
    with virtual_clock():
        for goal in (45, 44):
            await bed.use("number", "light_level", "set_value", value=goal)
            emitted = payloads(bed.client)
    assert emitted == frames(113) + frames(70)
    await hass.services.async_call("light", "turn_off", {"entity_id": light}, blocking=True)
    assert payloads(bed.client) == ["00", *frames(70)]
    await hass.services.async_call("light", "turn_on", {"entity_id": light}, blocking=True)
    assert payloads(bed.client) == ["2C", *frames(70)]


@pytest.mark.parametrize("feedback", [True, False])
async def test_brightness_request_after_toggle(add_skye, hass, feedback):
    bed = await add_skye("RevPLC")
    [light] = [e.entity_id for e in er.async_get(hass).entities.values() if e.domain == "light"]
    with virtual_clock():
        await hass.services.async_call("light", "turn_on", {"entity_id": light}, blocking=True)
        assert payloads(bed.client) == ["64", *frames(70)]
        await bed.use("number", "light_level", "set_value", value=0)
        assert payloads(bed.client) == ["00", *frames(70)]
        await bed.use("number", "light_level", "set_value", value=6)
        assert payloads(bed.client) == ["03", "06", *frames(70)]
        if not feedback:
            # Successful writes can outpace notifications and status reads can fail.
            bed.client.handlers[char("10a0")] = MagicMock()
            bed.client.read_gatt_char.side_effect = BleakError("Read failed")
        await hass.services.async_call("light", "turn_off", {"entity_id": light}, blocking=True)
        assert payloads(bed.client) == ["00", *frames(70)]
        slider = bed.entity("number", "light_level")
        assert float(hass.states.get(slider).state) == 0
        assert hass.states.is_state(light, "off")
        await bed.use("number", "light_level", "set_value", value=6)
        assert payloads(bed.client) == ["06", *frames(70)]
        assert float(hass.states.get(slider).state) == 6
        assert hass.states.is_state(light, "on")
        await bed.use("number", "light_level", "set_value", value=12)
        assert payloads(bed.client) == ["09", "0C", *frames(70)]
        assert float(hass.states.get(slider).state) == 12


async def test_light_report_during_write_wins_over_command(add_skye, hass):
    bed = await add_skye("RevPLC")
    receive = bed.client.handlers[char("10a0")]
    bed.client.handlers[char("10a0")] = lambda sender, _: receive(sender, bytearray([2]))
    bed.client.read_gatt_char.side_effect = BleakError("Read failed")
    with virtual_clock():
        await bed.use("number", "light_level", "set_value", value=3)
    assert payloads(bed.client) == ["03", *frames(70)]
    assert float(hass.states.get(bed.entity("number", "light_level")).state) == 2


def comfort(head, foot, third, mh, mf):
    request = {"head_position": head, "foot_position": foot, "head_massage": mh, "foot_massage": mf}
    if third is not None:
        request["lumbar_position"] = third
    return request


@pytest.mark.parametrize("name", ["RPLC", "RevPLC"])
async def test_stored_alarm(add_skye, name):
    direct = name in P2
    bed = await add_skye(name)
    if not direct:
        bed.client.handlers[DATA_108](None, bytearray([85] + [0] * 8))
    with patch("homeassistant.util.dt.now", return_value=NOW):
        await bed.act(
            "set_alarm",
            enabled=True,
            time="07:00:00",
            head_position=25 if direct else 75,
            foot_position=10 if direct else 80,
            head_massage_level=5,
            foot_massage_level=3,
            **({"lumbar_position": 4} if direct else {}),
        )
        assert payloads(bed.client) == frames(75 if direct else 78)
        with pytest.raises(ServiceValidationError):
            await bed.act("set_alarm", enabled=False)
        assert not written(bed.client)
        if direct:
            await bed.act("set_alarm", enabled=False, confirm_slot_overwrite=True)
            assert payloads(bed.client) == frames(77)


@pytest.mark.parametrize("n", [121, 122])
async def test_reload(add_skye, n):
    inputs = V[f"V{n}"]["inputs"]
    bed = await add_skye("RevPLC", firmware=bytes(reversed(inputs["firmware"])))
    alarms = [
        {
            "enabled": enabled,
            "time": when,
            "weekdays": [("monday", "tuesday", "wednesday")[d - 1] for d in days],
            "comforts": [comfort(*v) for v in settings],
        }
        for enabled, when, days, _, settings in inputs["entries"]
    ]
    now = datetime.fromisoformat(inputs["now"]).replace(tzinfo=UTC)
    with patch("homeassistant.util.dt.now", return_value=now), virtual_clock() as clock:
        with pytest.raises(ServiceValidationError):
            await bed.act(
                "skye_reload_alarms",
                confirmed=True,
                alarms=[*alarms, {**alarms[-1], "comforts": [{}]}],
            )
        assert not written(bed.client)
        rows = timed(bed.client, clock)
        await bed.act("skye_reload_alarms", confirmed=True, alarms=alarms)
    assert [r.split(": ")[1] for _, r in rows] == frames(n)
    assert [at for at, _ in rows] == [0] * 3 + ([4] * 4 if n == 121 else [0] * 4)


async def test_reload_during_second_reading_of_repeated_hour(add_skye):
    bed = await add_skye("RevPLC")
    now = datetime(2027, 10, 31, 2, 15, tzinfo=ZoneInfo("Europe/Oslo"), fold=1)
    alarm = {
        "time": "02:30:17", "weekdays": ["sunday"], "comforts": [comfort(25, 10, 4, 5, 3)]
    }
    with patch("homeassistant.util.dt.now", return_value=now):
        await bed.act("skye_reload_alarms", confirmed=True, alarms=[alarm])
    assert payloads(bed.client) == [
        "02", "8C 19 0A 04 05 03 00 0F 11 00", "01 03 0C 00 00 0F 11 00"
    ]


@pytest.mark.parametrize("read_only", ["10c0", "10d0"])
async def test_reload_needs_both_writable_channels_before_clearing(add_skye, read_only):
    bed = await add_skye("RevPLC", read_only=(read_only,))
    alarm = {"time": "07:00", "weekdays": ["monday"], "comforts": [comfort(25, 10, 4, 5, 3)]}
    with patch("homeassistant.util.dt.now", return_value=NOW), pytest.raises(ServiceValidationError):
        await bed.act("skye_reload_alarms", confirmed=True, alarms=[alarm])
    assert not written(bed.client)
    assert bed.runtime.controller.alarm_capability is None


@pytest.mark.parametrize("n", [119, 120])
async def test_phone_sequences(add_skye, hass, n):
    bed = await add_skye("Reverie")
    bed.client.handlers[DATA_108](None, bytearray.fromhex("5500000000000000"))
    assert bed.runtime.controller.alarm_capability is None
    with (
        virtual_clock() as clock,
        patch.object(hass.loop, "call_later", asyncio.get_running_loop().call_later),
    ):
        rows = timed(bed.client, clock)
        if n == 119:
            await bed.act("skye_wake_up", comfort=comfort(1, 0, None, 5, 3))
            await run_for(clock, 1)
            bed.client.handlers[DATA_108](None, bytearray.fromhex("5501000000000000"))
            await run_for(clock, 4)
        else:
            await bed.act(
                "reverie_run_routine",
                steps=[
                    {"duration_minutes": 1, "comfort": comfort(0, 0, None, 5, 3)},
                    {"duration_minutes": 2, "comfort": comfort(0, 0, None, 0, 0)},
                ],
            )
            await run_for(clock, 61)
        assert [row for _, row in rows] == frames(n)
        assert [t for t, _ in rows] == ([0, 3.5, 4, 4, 4.5] if n == 119 else [0, 0.5, 60, 60.5])
        await bed.act("stop_all")


@pytest.mark.parametrize("version", [b"\x00\x01", b"\x03\x01"])
async def test_direct_comfort(add_skye, version):
    bed = await add_skye("RevPLC", firmware=version)
    with virtual_clock() as clock:
        rows = timed(bed.client, clock)
        await bed.act("reverie_set_comfort", comfort=comfort(25, 10, 4, 5, 3))
        await run_for(clock, 11)
        assert rows == (
            [
                (0, "1041: 19"),
                (7.7, "1042: 0A"),
                (9.2, "1061: 1E"),
                (9.4, "1060: 12"),
                (10.2, "1040: 04"),
            ]
            if version[0] == 0
            else [(0, "10D0: " + frames(73)[0])]
        )


@pytest.mark.parametrize("n", [101, 102])
def test_service_order(n):
    mapping = {"108": SERVICE_108, "DB801000": SERVICE_110, "1530": app.VERSION_SERVICE}
    mode = None
    sequence = []
    for service, name in V[f"V{n}"]["inputs"]["services"]:
        mode = select_receiver(mode, mapping[service], name)
        sequence.append((app.OLD, app.NEW, app.DIRECT).index(mode))
    assert sequence == V[f"V{n}"]["state"]


@pytest.mark.parametrize("name", P1 + P2)
async def test_two_receivers(
    hass,
    name,
    monkeypatch,
    enable_custom_integrations,
    mock_coordinator_connected,
    mock_establish_connection,
):
    addresses = (ADDRESS, "AA:BB:CC:DD:EE:22")
    clients = {a: receiver(name) for a in addresses}
    data = build_pair_entry_data(
        *[await setup_data(hass, "view", a) for a in addresses], name="King"
    )

    def connect(_cls, device, *_args, **_kwargs):
        client = clients[device.address]
        client.address = device.address
        client.is_connected = True
        return client

    mock_establish_connection.side_effect = connect
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.select_adapter",
        AsyncMock(
            side_effect=lambda _ha, address, *_a, **_k: AdapterSelectionResult(
                BLEDevice(address, name, {}), "local", -55, True, ["local"]
            )
        ),
    )
    entry = MockConfigEntry(domain=const.DOMAIN, data=data, version=5, minor_version=14)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    pair = entry_runtime(hass, entry.entry_id)
    assert isinstance(pair, PairedBedCoordinator)
    device = next(
        d
        for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        if d.via_device_id is None
    )
    left, right = clients.values()
    if name == "RevPLB":
        # Both sides use one slider, even if the other side reports its maximum.
        right.handlers[char("1060")](None, bytearray([60]))
    if name == "RevPLC":
        # The first write is still in flight when the release goes to both sides.
        write = left.write_gatt_char.side_effect

        async def delayed(channel, data, **kwargs):
            if getattr(channel, "uuid", channel) == char("1060"):
                await asyncio.sleep(0.1)
            await write(channel, data, **kwargs)

        left.write_gatt_char.side_effect = delayed
    for client in clients.values():
        written(client)
        client.read_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call(
            const.DOMAIN,
            "hold_control",
            {"device_id": device.id, "control": "massage_foot_up", "duration": 0.3},
            blocking=True,
        )
    if name in P1:
        assert payloads(left) == payloads(right) == ["55 54 02 03"] * 2
        await pair.async_execute_controller_command(lambda c: c.lights_toggle(), side="left")
        assert payloads(left) == frames(62)
        assert not written(right)
        assert await hass.config_entries.async_unload(entry.entry_id)
        return
    assert payloads(left) == frames(111)[::2]
    assert payloads(right) == frames(111)[1::2]
    with virtual_clock():
        await pair.async_execute_controller_command(lambda c: c.set_light_level(44))
    for client in clients.values():
        assert payloads(client)[-2:] == frames(118)[:2]
    await pair.async_execute_controller_command(lambda c: c.lights_toggle(), side="right")
    assert payloads(right) == frames(116)
    assert not written(left)
    assert left.read_gatt_char.await_count == right.read_gatt_char.await_count
    await pair.async_execute_controller_command(lambda c: c.status())
    assert payloads(left) + payloads(right) == frames(118)
    await pair.async_execute_controller_command(lambda c: c.lights_off(), side="left")
    written(left)
    await pair.async_execute_controller_command(lambda c: c.lights_toggle())
    a, b = payloads(left), payloads(right)
    assert [a[0], b[0], *a[1:], *b[1:]] == frames(115)
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("name", ["RPLC", "RevPLC"])
async def test_timer_replacement(add_skye, name):
    bed = await add_skye(name)
    with virtual_clock() as clock:
        rows = timed(bed.client, clock)
        for minutes in (15, 10):
            await bed.use("select", "massage_timer", "select_option", option=f"{minutes} min")
        assert not rows
        await asyncio.sleep(601)
        await asyncio.sleep(1)
        assert rows == (
            [(600, "1060: 00"), (600, "1061: 00")] if name in P2 else [(600, frames(60)[0])]
        )


@pytest.mark.parametrize("name", ["Reverie", "RPLC_115", "RevPLB"])
async def test_card_release_and_cancel(add_skye, name):
    bed = await add_skye(name)
    with virtual_clock() as clock:
        for i, cancelled in enumerate((False, True), 1):
            lease = {"hold_owner": "card", "hold_generation": i}
            pressing = asyncio.create_task(
                bed.act("hold_control", control="massage_head_up", duration=1, **lease)
            )
            await run_for(clock, 0.2)
            await bed.act("stop_all", hold_cancelled=cancelled, **lease)
            await pressing
            emitted = payloads(bed.client)
            if cancelled:
                assert not emitted
            else:
                assert emitted == (["06"] if name in P2 else ["55 53 01 07"])
        for control in ("back_up", "legs_down"):
            pressing = asyncio.create_task(bed.act("hold_control", control=control, duration=2))
            await run_for(clock, 0.2)
            await bed.act("stop_all")
            await pressing
            emitted = payloads(bed.client)
            cleanup = frames(26) * 3 if name in P2 else frames(25)
            assert emitted[1:] == cleanup * 2


@pytest.mark.parametrize("name", ["Reverie", "RevPLC"])
async def test_identify_early_stop(add_skye, name):
    bed = await add_skye(name)
    with virtual_clock() as clock:
        task = asyncio.create_task(
            bed.runtime.async_execute_controller_command(lambda c: c._identify())
        )
        await run_for(clock, 0.5)
        await bed.act("stop_all")
        await task
    if name in P2:
        assert payloads(bed.client) == [
            *frames(54),
            *frames(67),
            *frames(61),
            *frames(61),
            *frames(66),
            *frames(26) * 3,
        ]
    else:
        assert payloads(bed.client) == frames(103) + frames(25)


async def test_missing_positions_prevent_unverified_timing(add_skye):
    bed = await add_skye("RPLC")
    with pytest.raises(ServiceValidationError) as refused:
        await bed.act("reverie_set_comfort", comfort=comfort(25, 10, None, 5, 3))
    assert refused.value.translation_key == "skye_position_needed"
    assert not written(bed.client)


@pytest.mark.parametrize("name", P2)
async def test_raw_massage_bounds(add_skye, name):
    bed = await add_skye(name, "view")
    for zone, key, n in (("head", "1061", 45), ("foot", "1060", 54)):
        for i in range(n, n + 4):
            inputs = V[f"V{i:03}"]["inputs"]
            bed.client.handlers[char(key)](None, bytearray([inputs["current"]]))
            direction = "up" if inputs["up"] else "down"
            await bed.use("button", f"massage_{zone}_{direction}", "press")
            assert payloads(bed.client) == frames(i)
        for raw, direction in ((55, "up"), (0, "down")):
            bed.client.handlers[char(key)](None, bytearray([raw]))
            await bed.use("button", f"massage_{zone}_{direction}", "press")
            assert not written(bed.client)
        await bed.use("number", f"massage_{zone}_intensity", "set_value", value=10)
        assert payloads(bed.client) == frames(n - 1)


async def test_new_108_reload(add_skye):
    bed = await add_skye("RPLC_115")
    bed.client.handlers[DATA_108](None, bytearray.fromhex("550000000000000000"))
    with patch("homeassistant.util.dt.now", return_value=NOW):
        await bed.act(
            "skye_reload_alarms",
            confirmed=True,
            alarms=[
                {
                    "time": "07:00:00",
                    "weekdays": ["monday"],
                    "comforts": [comfort(75, 80, None, 5, 3)],
                },
                {
                    "time": "05:58:57",
                    "weekdays": ["monday"],
                    "comforts": [comfort(0, 0, None, 0, 0)],
                },
            ],
        )
    assert payloads(bed.client) == frames(78) + frames(79)


async def test_110_next_slot_and_zero_comfort(add_skye):
    bed = await add_skye("RevPLB", layout=2)
    await bed.act("reverie_set_comfort", comfort=comfort(0, 0, 0, 0, 0))
    assert payloads(bed.client) == frames(74)
    with patch("homeassistant.util.dt.now", return_value=NOW.replace(second=0)):
        await bed.act(
            "set_alarm",
            enabled=True,
            time="05:58:00",
            slot=2,
            head_position=0,
            foot_position=0,
            lumbar_position=0,
            head_massage_level=0,
            foot_massage_level=0,
        )
    assert payloads(bed.client) == frames(76)


@pytest.mark.parametrize(
    "mode", ["missing_name", "unknown", "version_only", "wrong_characteristic"]
)
async def test_no_matching_channel(mode):
    name = {"missing_name": None, "unknown": "RevPLC_suffix"}.get(mode, "RevPLC")
    client = receiver("RPLC" if mode == "wrong_characteristic" else "RevPLC")
    if mode == "version_only":
        client.services = Services([s for s in client.services if s.uuid == app.VERSION_SERVICE])
    if mode == "wrong_characteristic":
        client.services[0].characteristics = []
    coordinator = MagicMock(
        client=client,
        controller_state={},
        cancel_command=asyncio.Event(),
        entry=SimpleNamespace(data={}),
    )
    coordinator.hass.async_add_import_executor_job = AsyncMock(side_effect=lambda f, *a: f(*a))
    with pytest.raises(BedNotConnectedError):
        await create_controller(coordinator, APP, "view", client, name)
    client.write_gatt_char.assert_not_called()


async def test_role_matching_and_release_order():
    client = receiver("RevPLC")
    channels = client.services.get_service(SERVICE_110).characteristics
    head = client.services.get_characteristic(char("1021"))
    head.uuid = "aaaa" + head.uuid[4:]
    channels.reverse()
    coordinator = MagicMock(
        client=client,
        controller_state={},
        cancel_command=asyncio.Event(),
        entry=SimpleNamespace(data={}),
    )
    coordinator.hass.async_add_import_executor_job = AsyncMock(side_effect=lambda f, *a: f(*a))
    controller = await create_controller(coordinator, APP, "view", client, "RevPLC")
    with virtual_clock():
        await controller.hold_control("back_up", 100)
    calls = client.write_gatt_char.await_args_list
    assert [call.args[0].uuid for call in calls] == [
        head.uuid,
        char("1020"),
        char("1022"),
        head.uuid,
    ]
    assert all(call.kwargs["response"] for call in calls)
    assert payloads(client) == frames(106)


async def test_slot_validation_precedes_reload_clear(add_skye):
    bed = await add_skye("RevPLC")
    for confirmed, entries in (
        (False, []),
        (True, [{"time": "07:00", "weekdays": ["monday"], "comforts": []}] * 117),
    ):
        with (
            patch("homeassistant.util.dt.now", return_value=NOW),
            pytest.raises(ServiceValidationError),
        ):
            await bed.act("skye_reload_alarms", confirmed=confirmed, alarms=entries)
        assert not written(bed.client)


@pytest.mark.parametrize("name", ["Reverie", "RPLC_115", "RevPLC"])
async def test_native_setter_clamps(add_skye, name):
    """Exercise the native boundaries that the HA number UI already enforces."""
    bed = await add_skye(name, "view")

    async def setters(c):
        if name in P1:
            for axis, n in (("back", 28), ("legs", 33)):
                await c.set_motor_position(axis, 110)
                assert payloads(bed.client) == frames(n)
            for zone, n in (("head", 41), ("foot", 50)):
                await c.set_massage_intensity(zone, 12)
                assert payloads(bed.client) == frames(n)
        else:
            for axis, n in (("back", 29), ("legs", 34), ("lumbar", 37)):
                await c.set_motor_position(axis, -2)
                await c.set_motor_position(axis, 110)
                assert payloads(bed.client) == frames(n) + frames(n + 2)
            for zone, n in (("head", 42), ("foot", 51)):
                await c.set_massage_intensity(zone, 0)
                assert payloads(bed.client) == frames(n)

    await bed.runtime.async_execute_controller_command(setters)


async def test_light_low_clamp_and_saved_toggle(add_skye):
    bed = await add_skye("RevPLB")
    with virtual_clock():
        for level in (2, 0, 5):
            await bed.use("number", "light_level", "set_value", value=level)
        assert [frame for frame in payloads(bed.client) if frame not in frames(70)][1:] == frames(
            114
        )
        await bed.use("number", "light_level", "set_value", value=22)
        written(bed.client)
        for n in (63, 64):
            await bed.runtime.async_execute_controller_command(lambda c: c.lights_toggle())
            assert payloads(bed.client) == frames(n) + frames(70)


async def test_110_malformed_status_does_not_switch_layout(add_skye):
    bed = await add_skye("RevPLB", layout=2)
    for uuid in (FIRMWARE, char("10e0"), char("1040"), char("10a0")):
        bed.client.handlers[uuid](None, bytearray())
    bed.client.handlers[FIRMWARE](None, bytearray([1]))
    bed.client.handlers[char("10e0")](None, bytearray([0, 0]))
    assert bed.runtime.controller.model.third_motor == "tilt"
    assert bed.runtime.controller.protocol_diagnostics["firmware"] == (1, 3)
    assert not written(bed.client)


@pytest.mark.parametrize(
    ("name", "layout"),
    [(name, 0) for name in P1] + [(name, layout) for name in P2 for layout in range(3)],
)
async def test_routine_steps(add_skye, hass, name, layout):
    bed = await add_skye(name, layout=layout)
    direct = name in P2
    if not direct:
        bed.client.handlers[DATA_108](None, bytearray.fromhex("550000000000000000"))
    first = comfort(25, 10, 4, 5, 3) if direct else comfort(0, 0, None, 5, 3)
    last = comfort(0, 0, 0 if direct else None, 0, 0)
    with (
        virtual_clock() as clock,
        patch.object(hass.loop, "call_later", asyncio.get_running_loop().call_later),
    ):
        await bed.act(
            "reverie_run_routine",
            steps=[{"comfort": setting, "duration_minutes": 1} for setting in (first, last)],
        )
        await run_for(clock, 61)
        assert payloads(bed.client) == (frames(73) + frames(74) if direct else frames(120))
        await bed.act("stop_all")
