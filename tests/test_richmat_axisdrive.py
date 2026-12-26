"""AxisDrive's sealed codec vectors and qualified Home Assistant controls."""

import asyncio
from datetime import UTC, datetime
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from aioesphomeapi import BluetoothProxyFeature
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient
from homeassistant.components.light import DATA_COMPONENT as LIGHTS
from homeassistant.components.light import ColorMode
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.richmat_classic import protocol as p
from custom_components.adjustable_bed.beds.richmat_classic.axisdrive import (
    AxisDriveController,
    select_axisdrive,
)
from custom_components.adjustable_bed.beds.richmat_classic.caller import Selection, selected_operand
from custom_components.adjustable_bed.beds.richmat_classic.discovery import matching_apps
from custom_components.adjustable_bed.beds.richmat_classic.profiles import load_catalog
from custom_components.adjustable_bed.beds.richmat_classic.receive import ReceiveState
from custom_components.adjustable_bed.beds.richmat_classic.requests import Request
from custom_components.adjustable_bed.beds.richmat_classic.resource_protocol import lamp_timeout
from custom_components.adjustable_bed.beds.richmat_classic.transport import ROUTES
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import (
    BED_TYPE_RICHMAT_CLASSIC_APPS,
    CONF_BED_TYPE,
    CONF_CONNECTION_MODE,
    CONF_MOTOR_PULSE_COUNT,
    CONF_PRODUCT_TYPE,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import get_bed_type_options
from custom_components.adjustable_bed.profiles import axisdrive as axisdrive_profile
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON
from tests.hold_lease_wire import virtual_clock
from tests.richmat_axisdrive_vectors import CATALOG, VECTORS
from tests.test_richmat_classic_transport import Service, Services, channel

ADDRESS = "AA:BB:CC:DD:EE:FF"
HEAD_UP = "6e01002493"
END = "6e01006edd"
LED_QUERY = "6e0a000179"
AROMA_QUERY = "6e1a000088"
LED_OFF_REPORT = "6e0e00017d"
LED_ON_REPORT = "6e0e00037f"
LED_RGB = "6e0cff017a6e0dddff57"


@pytest.mark.parametrize("row", VECTORS, ids=[row["id"] for row in VECTORS])
def test_sealed_vectors(row):
    data = row["inputs"]
    if "notification" in data:
        state = ReceiveState()
        packet = bytes.fromhex(data["notification"])
        state.feed(b"\x12" + packet[:2], app="axisdrive", layout="WLRM", desk_bound=False)
        state.feed(packet[2:] + b"\x6e", app="axisdrive", layout="WLRM", desk_bound=False)
        assert state.value_event == row["expected_bytes"]
        assert state.buffer == "6e"
        return
    if "resource_hex" in data or "tag" in data:
        decoded = p.decode_resource(data.get("resource_hex", data.get("tag")))
        assert decoded is not None
        frame = p.control(decoded, "RAW" if row["protocol"] == "P1" else "FRAMED")
    elif "requested_route" in data:
        frame = p.INITIALIZE
    elif "rgb" in data:
        frame = p.rgb(*bytes.fromhex(data["rgb"]))
    elif "seconds" in data:
        frame = lamp_timeout(data["seconds"])
    else:
        frames = p.alarm(data["minutes"], int(data["action_opcode"], 16))
        assert " then ".join(frame.hex() for frame in frames) == row["expected_bytes"]
        return
    assert frame.hex() == row["expected_bytes"]


@pytest.mark.parametrize("layout", CATALOG)
def test_exact_qualified_layout_commands(layout):
    model = load_catalog("axisdrive").models[layout]
    actual = []
    for button in model.controls:
        actions = [button.node, button.status]
        for wire in ("RAW", "FRAMED"):
            for argument in (1 if button.status == 1 else 2, 3):
                operand = (
                    None
                    if argument == 3 and button.status != 3
                    else selected_operand(button, wire, argument, Selection())
                )
                actions.append(
                    p.control(operand, wire).hex() if isinstance(operand, bytes) else None
                )
        actual.append(actions)
    assert actual == CATALOG[layout]


def _route(index, write="write", receive="notify"):
    uuid, writer, reader, _ = ROUTES[index]
    characteristics = [channel(writer, write), channel(reader, receive)]
    for offset, characteristic in enumerate(characteristics, start=1):
        characteristic.handle = index * 10 + offset
        characteristic.descriptors = []
    return Service(uuid, characteristics)


def _client(*services):
    return SimpleNamespace(
        address=ADDRESS,
        is_connected=True,
        services=Services(services),
        disconnect=AsyncMock(),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(),
    )


def _controller(client, layout="B6RM", name=None):
    coord = MagicMock(client=client, address=ADDRESS, cancel_command=asyncio.Event(), position_started_at=None)
    coord.entry.data = {
        CONF_PROTOCOL_VARIANT: "axisdrive",
        CONF_PRODUCT_TYPE: layout,
        CONF_MOTOR_PULSE_COUNT: 1,
    }
    ctrl = AxisDriveController(coord, device_name=name)
    return ctrl, coord


def _writes(client):
    return [call.args[1].hex() for call in client.write_gatt_char.await_args_list]


def _notify(client, frame):
    sender, callback = client.start_notify.await_args.args
    callback(sender, bytearray.fromhex(frame))


async def test_u3rm_selects_each_tagged_motor_on_the_current_link():
    client = _client(_route(0))
    controller, _ = _controller(client, layout="U3RM")
    with virtual_clock():
        await controller.start_notify()
        selector = next(spec for spec in controller.controller_select_specs if spec.key == "axisdrive_selected_motor")
        assert selector.options == ("3", "4", "5")
        for choice in selector.options:
            await selector.select_fn(controller, choice)
            await controller.execute_action(8)
            await controller.execute_action(11)
    assert _writes(client) == [
        "6e02010071", "6e01003fae", "6e01006edd", "6e010040af", "6e01006edd",
        "6e010041b0", "6e01006edd", "6e010042b1", "6e01006edd",
        "6e010071e0", "6e01006edd", "6e010072e1", "6e01006edd",
    ]


def test_offline_light_follows_what_the_legacy_operand_does():
    # Before the wire is known, offer the light only where Nordic UART keeps it a light.
    for layout, expected in (("ONRM", True), ("THRM", True), ("A3RM", False), ("R2RM", False)):
        controller, _ = _controller(_client(_route(0)), layout=layout)
        assert controller.supports_lights is expected, layout


@pytest.mark.parametrize("layout", ["ONRM", "THRM"])
@pytest.mark.parametrize(("route", "frames"), [(0, ["6e02010071", "6e01003cab", "6e01006edd"]), (2, ["43", "6e"])])
async def test_legacy_light_toggle_reaches_the_light_on_both_wires(layout, route, frames):
    # The app's Nordic route sends the light node's legacy operand (com_msg_ubl_on_off_old).
    client = _client(_route(route))
    controller, _ = _controller(client, layout=layout)
    with virtual_clock():
        await controller.start_notify()
        assert controller.supports_lights and controller.supports_light_toggle_control
        await controller.lights_toggle()
    assert _writes(client) == frames


@pytest.mark.parametrize(("route", "frames"), [(0, ["6e02010071", "6e010037a6", "6e01006edd"]), (2, ["37", "6e"])])
async def test_gvrm_head_sends_legacy_operand_and_foot_leaves_it_unassigned(route, frames):
    client = _client(_route(route))
    controller, _ = _controller(client, layout="GVRM")
    with virtual_clock():
        await controller.start_notify()
        selector = next(spec for spec in controller.controller_select_specs if spec.key == "richmat_classic_head_foot")
        await controller.execute_action(5)
        await selector.select_fn(controller, "foot")
        assert not controller.controller_button_available("richmat_classic_5")
        await controller.execute_action(5)
    assert _writes(client) == frames


@pytest.mark.parametrize("route", [0, 2])
async def test_gvrm_lounge_and_flat_are_held_and_nordic_only(route):
    client = _client(_route(route))
    controller, _ = _controller(client, layout="GVRM")
    with virtual_clock():
        await controller.start_notify()
        specs = {spec.key: spec for spec in controller.controller_button_specs}
        for node, name in [(9, "Lounge"), (13, "Flat")]:
            key = f"richmat_classic_{node}"
            assert key not in specs
            assert not controller.controller_button_available(key)
            nordic = f"{key}_raw"
            assert controller.controller_button_available(nordic) == (route == 2)
            if route == 2:
                spec = specs[nordic]
                assert (spec.name, spec.requires_confirmation) == (name, False)
                assert spec.hold is not None and nordic in controller.held_control_options
                await spec.press_fn(controller)
            else:
                assert nordic not in specs
        assert {specs[f"richmat_classic_{node}"].name for node in (5, 7, 8, 11, 12)} == {
            "Massage 1 intensity up", "Head up", "Massage 1 on/off", "Head down",
            "Massage 1 intensity down",
        }
    assert _writes(client) == (["6e02010071"] if route == 0 else ["43", "6e", "45", "6e"])


@pytest.mark.parametrize(("layout", "minutes", "frame"), [("D1RM", 300, "6e010061d0"), ("Y6RM", 15, "6e01005fce")])
async def test_axisdrive_direct_timer_paths_keep_framing_on_nordic(layout, minutes, frame):
    client = _client(_route(2))
    controller, _ = _controller(client, layout=layout)
    with virtual_clock():
        await controller.start_notify()
        await controller.set_massage_timer(minutes)
    assert _writes(client) == [frame]


async def test_axisdrive_alarm_combines_and_restores_a_layout_preset_with_its_massage_zones():
    client = _client(_route(0))
    controller, _ = _controller(client, layout="A9RM")
    capability = controller.alarm_capability
    assert capability is not None
    assert "both" in capability.massage_zones
    alarm = AlarmRequest(
        enabled=True, hour=7, wake_action="zero_g", massage=True, massage_zone="both",
        reference_time=datetime(2026, 12, 5, 6, 59, tzinfo=UTC),
    )

    def reply(_, data, **kwargs):
        frame = {
            "6e08010178": "6e09010078",
            "6e060079ed": "6e07010177",
        }.get(data.hex())
        if frame:
            _notify(client, frame)

    with virtual_clock(), patch.object(AlarmRequest, "minutes_until", return_value=1):
        await controller.start_notify()
        client.write_gatt_char.side_effect = reply
        await controller.configure_alarm(alarm)
    assert _writes(client)[-2:] == ["6e05010074", "6e060079ed"]

    saved = controller.persisted_app_state
    assert saved["alarm_selection"] == "node_13+node_17"
    restored, _ = _controller(_client(_route(0)), layout="A9RM")
    restored.restore_persisted_app_state(saved)
    assert restored.persisted_app_state == saved


@pytest.mark.parametrize(
    ("index", "first", "end"),
    (
        (0, "6e01002493", "6e01006edd"),
        (1, "6e01002493", "6e01006edd"),
        (2, "24", "6e"),
        (3, "6e01002493", "6e01006edd"),
    ),
)
async def test_ordered_fixed_routes_and_wire_timing(index, first, end):
    selected = _route(index, "write-without-response", "indicate")
    client = _client(*(_route(i) for i in reversed(range(index + 1, 4))), selected)
    ctrl, _ = _controller(client, name="TWRM display overlap")
    events = []
    with virtual_clock() as clock:
        client.start_notify.side_effect = lambda *_: events.append((clock.now, "subscribe"))
        client.write_gatt_char.side_effect = lambda _, data, **kw: events.append(
            (clock.now, data.hex())
        )
        await ctrl.start_notify()
        since = clock.now
        await ctrl.execute_action(4, hold_ms=300)
    assert client.start_notify.await_args.args[0] is selected.characteristics[1]
    for call in client.write_gatt_char.await_args_list:
        assert call.args[0] is selected.characteristics[0]
        assert call.kwargs == {"response": False}
    assert events[: len(events) - 3] == (
        [(0, "subscribe")] if index == 2 else [(0, "subscribe"), (0.3, "6e02010071")]
    )
    assert [(round((at - since) * 1000), frame) for at, frame in events[-3:]] == [
        (0, first),
        (150, first),
        (350, end),
    ]


@pytest.mark.parametrize("failure", (False, BleakError("could not subscribe")))
async def test_initializer_requires_subscription(failure):
    client = _client(_route(0))
    if isinstance(failure, Exception):
        client.start_notify.side_effect = failure
    else:
        client.start_notify.return_value = failure
    ctrl, _ = _controller(client)
    with virtual_clock():
        await ctrl.start_notify()
        await ctrl.execute_action(4, hold_ms=1)
    assert _writes(client) == [HEAD_UP, END]


def test_authoritative_roles_and_explicit_fallback():
    fixed = _route(0)
    fixed.characteristics[0].properties = ("write", "write-without-response")
    assert not select_axisdrive(_client(fixed), address=ADDRESS, third_service=False).response
    incomplete = _route(0)
    incomplete.characteristics.pop()
    with pytest.raises(ServiceValidationError) as err:
        select_axisdrive(_client(_route(2), incomplete), address=ADDRESS, third_service=True)
    assert err.value.translation_key == "axisdrive_gatt"

    third = Service(
        "third",
        [
            channel("old-write", "write"),
            channel("old-rx", "indicate"),
            channel("last-write", "write-without-response"),
            channel("last-rx", "read"),
        ],
    )
    client = _client(Service("first", []), Service("second", []), third)
    with pytest.raises(ServiceValidationError):
        select_axisdrive(client, address=ADDRESS, third_service=False)
    session = select_axisdrive(client, address=ADDRESS, third_service=True)
    assert (session.wire, session.write.uuid, session.notify.uuid, session.response) == (
        "RAW",
        "last-write",
        "last-rx",
        False,
    )
    third.characteristics = [channel("new-write", "write")]
    with pytest.raises(ServiceValidationError):
        select_axisdrive(client, address=ADDRESS, third_service=True)


async def test_replaced_session_never_receives_old_release_or_notifications():
    first, second = _client(_route(0)), _client(_route(2))
    ctrl, coord = _controller(first)
    with virtual_clock():
        await ctrl.start_notify()
        moving = asyncio.create_task(ctrl.execute_action(4, hold_ms=1000))
        await asyncio.sleep(0.01)
        coord.cancel_command.set()
        ctrl.on_disconnect()
        coord.client = second
        await ctrl.start_notify()
        await moving
        _notify(first, "6e0e00037f")
    assert _writes(first) == ["6e02010071", "6e01002493"]
    assert not _writes(second)
    assert not ctrl._receive.light_capable


@pytest.mark.parametrize(
    ("layout", "node", "route", "short", "save", "threshold"),
    (
        ("A3RM", 13, 2, "42", "2b", 3000),
        ("A3RM", 13, 0, "6e01002e9d", "6e01002b9a", 3000),
        ("WLRM", 14, 0, "6e0100309f", "6e01002d9c", 4950),
        ("Y4RM", 12, 2, "f0", "f1", 4950),
    ),
)
async def test_layout_taps_and_long_gestures(layout, node, route, short, save, threshold):
    client = _client(_route(route))
    ctrl, _ = _controller(client, layout=layout)
    with virtual_clock() as clock:
        await ctrl.start_notify()
        frames = []
        client.write_gatt_char.side_effect = lambda _, data, **kw: frames.append(
            (clock.now, data.hex())
        )
        since = clock.now
        await ctrl.execute_action(node)
        end = "6e" if route == 2 else "6e01006edd"
        assert [(round((at - since) * 1000), frame) for at, frame in frames] == [
            (0, short),
            (150, end),
        ]
        frames.clear()
        since = clock.now
        await ctrl.execute_action(node, long=True)
        assert [(round((at - since) * 1000), frame) for at, frame in frames] == [
            (threshold, save),
            (threshold + 150, end),
        ]


async def test_hold_mode_writes_selection_and_changes_which_controls_can_repeat():
    client = _client(_route(0))
    ctrl, _ = _controller(client, "YGRM")
    with virtual_clock():
        await ctrl.start_notify()
        assert ctrl.controller_button_available("richmat_classic_21")
        assert "richmat_classic_18_hold" not in ctrl.execution.hold_controls
        await ctrl.select_hold("hold")
        assert "richmat_classic_18_hold" in ctrl.execution.hold_controls
        await ctrl.execute_action(18, hold_ms=300)
        await ctrl.select_hold("release")
        assert not ctrl.controller_button_available("richmat_classic_21")
    assert _writes(client) == [
        "6e02010071",
        "6e01002291",
        "6e01006edd",
        "6e01002e9d",
        "6e01002e9d",
        "6e01006edd",
        "6e01002190",
        "6e01006edd",
    ]


async def test_real_ha_flow_entry_and_hold_action(
    hass,
    mock_coordinator_connected,
    mock_establish_connection,
    enable_custom_integrations,
):
    assert "axisdrive" not in matching_apps("B6RM", (ROUTES[0][0],))
    assert {"value": "richmat_classic_apps:axisdrive", "label": "AxisDrive Bed Control app"} in [
        {"value": choice["value"], "label": choice["label"]} for choice in get_bed_type_options()
    ]
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    flow.context = {"source": "user"}
    flow._selected_bed_type = BED_TYPE_RICHMAT_CLASSIC_APPS
    flow._selected_protocol_variant = "axisdrive"
    form = await flow.async_step_manual_entry({CONF_ADDRESS: ADDRESS})
    assert form["step_id"] == "profile_questions"
    invalid = await flow.async_step_profile_questions({CONF_PRODUCT_TYPE: "TEST"})
    assert invalid["errors"] == {CONF_PRODUCT_TYPE: "richmat_classic_layout"}
    client = _client(_route(2), _route(0))
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client

    with patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=False):
        result = await flow.async_step_profile_questions({CONF_PRODUCT_TYPE: "B6RU"})
        assert result["step_id"] == "finish_settings"
        result = await flow.async_step_finish_settings(
            {CONF_NAME: "AxisDrive", CONF_CONNECTION_MODE: "always"}
        )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_PRODUCT_TYPE] == "B6RM"

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="AxisDrive",
        data=result["data"],
        version=flow.VERSION,
        minor_version=flow.MINOR_VERSION,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator)
    ctrl = runtime.controller
    assert isinstance(ctrl, AxisDriveController)
    registry = er.async_get(hass)
    up = next(
        item
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        if item.unique_id.endswith("_richmat_classic_4")
    )
    with virtual_clock():
        await hass.services.async_call(
            "button",
            "press",
            {"entity_id": up.entity_id},
            blocking=True,
        )
    frames = _writes(client)
    assert frames[0] == "6e02010071"
    assert set(frames[1:-1]) == {"6e01002493"}
    assert frames[-1] == "6e01006edd"
    assert up.device_id is not None
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call(
            DOMAIN,
            "hold_control",
            {"device_id": up.device_id, "control": "richmat_classic_4", "duration": 0.15},
            blocking=True,
        )
    assert _writes(client) == [HEAD_UP, END]
    assert all(
        call.kwargs["use_services_cache"] is False
        for call in mock_establish_connection.await_args_list
    )


async def test_alarm_and_led_settings_use_their_proven_queries_and_direct_frames():
    client = _client(_route(0))
    ctrl, _ = _controller(client, "WLRM")

    def reply(_, data, **kw):
        frame = {
            "6e08010178": "6e09010078",
            "6e0a000179": "6e0e00037f",
            "6e060130a5": "6e07010177",
        }.get(data.hex())
        if frame:
            _notify(client, frame)

    with virtual_clock():
        await ctrl.start_notify()
        client.write_gatt_char.side_effect = reply
        await ctrl.async_refresh_diagnostics()
        await ctrl.async_execute_richmat_classic_request(Request("rgb", color=(1, 221, 255)))
        await ctrl.async_execute_richmat_classic_request(Request("lamp_timeout", seconds=300))
        with patch.object(AlarmRequest, "minutes_until", return_value=300):
            await ctrl.configure_alarm(
                AlarmRequest(
                    enabled=True,
                    wake_action="memory_3",
                    reference_time=datetime(2026, 12, 3, tzinfo=UTC),
                )
            )
        with pytest.raises(ServiceValidationError):
            await ctrl.async_execute_richmat_classic_request(Request("massage_timer", progress=5))
    assert _writes(client) == [
        "6e02010071",
        "6e08010178",
        "6e0a000179",
        "6e0cff017a6e0dddff57",
        "6e0b002da6",
        "6e052c009f",
        "6e060130a5",
    ]
    assert ctrl.persisted_app_state["alarm_selection"] == "node_14"
    assert any(
        call.args == (UNDER_BED_LIGHTS_ON(True),)
        for call in ctrl._coordinator.handle_controller_state_updates.call_args_list
    )


async def test_raw_6brm_uses_actual_advertisement_name_and_170ms():
    client = _client(_route(2))
    ctrl, _ = _controller(client, layout="6BRM", name=" 6bRm receiver ")
    with virtual_clock() as clock:
        await ctrl.start_notify()
        writes = []
        client.write_gatt_char.side_effect = lambda _, data, **kw: writes.append(
            (clock.now, data.hex())
        )
        await ctrl.execute_action(4, hold_ms=340)
    assert [(round(at * 1000), frame) for at, frame in writes] == [
        (0, "34"),
        (170, "34"),
        (390, "6e"),
    ]


def _entry(hass, layout, address=ADDRESS):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="AxisDrive",
        data={
            CONF_ADDRESS: address,
            CONF_BED_TYPE: BED_TYPE_RICHMAT_CLASSIC_APPS,
            CONF_PROTOCOL_VARIANT: "axisdrive",
            CONF_PRODUCT_TYPE: layout,
            CONF_CONNECTION_MODE: "always",
        },
        version=AdjustableBedConfigFlow.VERSION,
        minor_version=AdjustableBedConfigFlow.MINOR_VERSION,
    )
    entry.add_to_hass(hass)
    return entry


def _entity(hass, entry, key):
    return next(
        entity
        for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if entity.unique_id.endswith("_" + key)
    )


async def _hold(hass, device_id, duration, control="richmat_classic_4"):
    await hass.services.async_call(
        DOMAIN,
        "hold_control",
        {"device_id": device_id, "control": control, "duration": duration},
        blocking=True,
    )


@pytest.fixture
async def linked_entry(
    hass, mock_coordinator_connected, mock_establish_connection, enable_custom_integrations
):
    async def setup(layout, route=0, address=ADDRESS):
        client = _client(_route(route))
        client.address = address
        client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
        mock_establish_connection.side_effect = None
        mock_establish_connection.return_value = client
        entry = _entry(hass, layout, address)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        runtime = entry_runtime(hass, entry.entry_id)
        assert isinstance(runtime, AdjustableBedCoordinator)
        assert isinstance(runtime.controller, AxisDriveController)
        client.write_gatt_char.reset_mock()
        return runtime, client, entry

    return setup


async def _query_light(hass, client, device_id, report):
    async def write(_endpoint, packet, **_kwargs):
        if packet.hex() == LED_QUERY:
            _notify(client, report)

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await hass.services.async_call(
            DOMAIN,
            "richmat_classic",
            {"device_id": device_id, "operation": "query"},
            blocking=True,
        )
    await hass.async_block_till_done()


@pytest.mark.parametrize("discover_rgb", [False, True])
async def test_ygrm_native_light_toggle_works_with_unknown_power(hass, linked_entry, discover_rgb):
    _, client, entry = await linked_entry("YGRM")
    row = _entity(hass, entry, "under_bed_lights")
    target = {"entity_id": row.entity_id}
    if discover_rgb:
        await _query_light(hass, client, row.device_id, LED_ON_REPORT)
        with virtual_clock():
            await hass.services.async_call("light", "toggle", target, blocking=True)
        assert hass.states.get(row.entity_id).attributes["supported_color_modes"] == [ColorMode.RGB]

    assert hass.states.get(row.entity_id).state == "unknown"
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call("light", "toggle", target, blocking=True)
    assert _writes(client) == ["6e01003cab", END]
    assert hass.states.get(row.entity_id).state == "unknown"


async def test_onrm_nordic_light_toggles_without_a_power_report(hass, linked_entry):
    _, client, entry = await linked_entry("ONRM", route=2)
    light = _entity(hass, entry, "under_bed_lights")
    assert hass.states.get(light.entity_id).state == "unknown"
    toggle = _entity(hass, entry, "toggle_light")
    assert hass.states.get(toggle.entity_id).attributes["light_toggle_fallback"] is True
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call(
            "button", "press", {"entity_id": toggle.entity_id}, blocking=True
        )
    assert _writes(client) == ["43", "6e"]


async def test_aroma_save_asks_for_the_accessory_first(hass, linked_entry):
    """The app's aroma page: asked for, then three times saved 150 ms apart."""
    _, client, entry = await linked_entry("YGRM")
    device_id = _entity(hass, entry, "under_bed_lights").device_id
    aroma = {"device_id": device_id, "operation": "aroma", "aroma_times": [10, 20, 3]}
    with virtual_clock(), pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "richmat_classic", aroma, blocking=True)
    # No aroma reply: only the question was sent.
    assert _writes(client) == [AROMA_QUERY]

    async def late_report():
        # The report may come after the app's 500 ms pause.
        await asyncio.sleep(0.8)
        _notify(client, "6e1a000189")

    reports = []

    async def write(_endpoint, packet, **_kwargs):
        if packet.hex() == AROMA_QUERY:
            reports.append(asyncio.create_task(late_report()))

    client.write_gatt_char.reset_mock()
    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await hass.services.async_call(DOMAIN, "richmat_classic", aroma, blocking=True)
        # Reported on this connection: the next save asks nothing.
        await hass.services.async_call(DOMAIN, "richmat_classic", aroma, blocking=True)
    saves = ["6e1b000a93", "6e1c00149e", "6e1d00038e"]
    assert _writes(client) == [AROMA_QUERY, *saves, *saves]
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "richmat_classic", {**aroma, "aroma_times": [10, 20, 13]}, blocking=True
        )


async def test_aroma_batch_asks_every_receiver_before_saving_any(hass, linked_entry):
    _, left, left_entry = await linked_entry("YGRM")
    _, right, right_entry = await linked_entry("YGRM", address="AA:BB:CC:DD:EE:12")

    async def answer(_endpoint, packet, *, client, **_kwargs):
        if packet.hex() == AROMA_QUERY:
            _notify(client, "6e1a000189")

    left.write_gatt_char.side_effect = partial(answer, client=left)
    devices = [_entity(hass, e, "under_bed_lights").device_id for e in (left_entry, right_entry)]
    aroma = {"device_id": devices, "operation": "aroma", "aroma_times": [10, 20, 3]}
    with virtual_clock(), pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "richmat_classic", aroma, blocking=True)
    # The second receiver has no aroma accessory: neither bed saves.
    assert _writes(left) == _writes(right) == [AROMA_QUERY]

    right.write_gatt_char.side_effect = partial(answer, client=right)
    for client in (left, right):
        client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call(DOMAIN, "richmat_classic", aroma, blocking=True)
    assert _writes(left) == ["6e1b000a93", "6e1c00149e", "6e1d00038e"]
    assert _writes(right) == [AROMA_QUERY, "6e1b000a93", "6e1c00149e", "6e1d00038e"]


@pytest.mark.parametrize("service", ["turn_on", "toggle"])
async def test_ygrm_query_promotes_loaded_light_for_explicit_rgb(hass, linked_entry, service):
    _, client, entry = await linked_entry("YGRM")
    row = _entity(hass, entry, "under_bed_lights")
    light = hass.data[LIGHTS].get_entity(row.entity_id)
    assert light is not None
    assert hass.states.get(row.entity_id).attributes["supported_color_modes"] == [ColorMode.ONOFF]

    await _query_light(hass, client, row.device_id, LED_OFF_REPORT)
    assert _writes(client) == ["6e08010178", LED_QUERY]
    assert hass.data[LIGHTS].get_entity(row.entity_id) is light
    assert hass.states.get(row.entity_id).attributes["supported_color_modes"] == [ColorMode.RGB]

    target = {"entity_id": row.entity_id}
    client.write_gatt_char.reset_mock()
    await hass.services.async_call(
        "light",
        service,
        {**target, "rgb_color": (1, 221, 255)},
        blocking=True,
    )
    assert _writes(client) == [LED_RGB]
    assert light.rgb_color == (1, 221, 255)
    assert hass.states.get(row.entity_id).state == "off"

    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call("light", "turn_on", target, blocking=True)
        await hass.services.async_call("light", "turn_on", target, blocking=True)
    assert _writes(client) == ["6e01003cab", END]
    assert hass.states.get(row.entity_id).state == "on"

    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call("light", "turn_off", target, blocking=True)
        await hass.services.async_call("light", "turn_off", target, blocking=True)
    assert _writes(client) == ["6e01003cab", END]
    assert hass.states.get(row.entity_id).state == "off"


async def test_ygrm_light_requires_fresh_color_report_after_reconnect(
    hass, linked_entry, mock_establish_connection
):
    _, client, entry = await linked_entry("YGRM")
    row = _entity(hass, entry, "under_bed_lights")
    light = hass.data[LIGHTS].get_entity(row.entity_id)
    assert light is not None
    target = {"entity_id": row.entity_id, "rgb_color": (1, 221, 255)}
    await _query_light(hass, client, row.device_id, LED_ON_REPORT)
    await hass.services.async_call("light", "turn_on", target, blocking=True)
    assert hass.states.get(row.entity_id).attributes["rgb_color"] == (1, 221, 255)
    client.write_gatt_char.reset_mock()

    disconnect = _entity(hass, entry, "disconnect")
    await hass.services.async_call(
        "button", "press", {"entity_id": disconnect.entity_id}, blocking=True
    )
    fresh = _client(_route(2))
    mock_establish_connection.return_value = fresh
    connect = _entity(hass, entry, "connect")
    await hass.services.async_call(
        "button", "press", {"entity_id": connect.entity_id}, blocking=True
    )
    _notify(client, LED_ON_REPORT)
    await hass.async_block_till_done()
    assert hass.data[LIGHTS].get_entity(row.entity_id) is light
    state = hass.states.get(row.entity_id)
    assert state.state == "unknown"
    assert state.attributes["supported_color_modes"] == [ColorMode.ONOFF]
    assert light.rgb_color is None
    assert _writes(fresh) == []

    with virtual_clock():
        await hass.services.async_call(
            "light", "toggle", {"entity_id": row.entity_id}, blocking=True
        )
    assert _writes(fresh) == ["3c", "6e"]
    fresh.write_gatt_char.reset_mock()

    await _query_light(hass, fresh, row.device_id, LED_ON_REPORT)
    assert hass.states.get(row.entity_id).attributes["supported_color_modes"] == [ColorMode.RGB]
    await hass.services.async_call("light", "turn_on", target, blocking=True)
    client.write_gatt_char.assert_not_awaited()
    assert _writes(fresh) == ["6e08010178", LED_QUERY, LED_RGB]
    assert hass.data[LIGHTS].get_entity(row.entity_id) is light
    assert hass.states.get(row.entity_id).attributes["rgb_color"] == (1, 221, 255)


async def test_hold_action_does_not_write_motion_after_gatt_lock_wait(
    hass, linked_entry, monkeypatch
):
    runtime, client, entry = await linked_entry("B6RM")
    controller = runtime.controller
    assert isinstance(controller, AxisDriveController)
    up = _entity(hass, entry, "richmat_classic_4")
    queued = asyncio.Event()
    send = controller._send_at

    async def observe(packet, **kwargs):
        if packet.hex() == HEAD_UP:
            queued.set()
        await send(packet, **kwargs)

    monkeypatch.setattr(controller, "_send_at", observe)
    with virtual_clock():
        async with controller._ble_lock:
            hold = asyncio.create_task(_hold(hass, up.device_id, 0.15))
            await queued.wait()
            await asyncio.sleep(0.2)
            client.write_gatt_char.assert_not_awaited()
        await hold
    assert _writes(client) == [END]


async def test_public_stop_deduplicates_an_end_already_in_flight(hass, linked_entry):
    runtime, client, entry = await linked_entry("B6RM")
    up = _entity(hass, entry, "richmat_classic_4")
    writing, settle = asyncio.Event(), asyncio.Event()

    async def write(_endpoint, packet, **_kwargs):
        if packet.hex() == END:
            writing.set()
            await settle.wait()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        hold = asyncio.create_task(_hold(hass, up.device_id, 0.15))
        await writing.wait()
        active = runtime.command_scheduler.active
        assert active is not None
        stop = asyncio.create_task(
            hass.services.async_call(
                DOMAIN,
                "stop_all",
                {"device_id": up.device_id},
                blocking=True,
            )
        )
        await active.context.cancel_event.wait()
        settle.set()
        await stop
        await hold
    # The hold sends its release once, and the Stop its own two frames.
    assert _writes(client) == [HEAD_UP, END, "6e010047b6", END]


async def test_cancelled_ygrm_selection_keeps_the_delivered_hold_mode(hass, linked_entry):
    runtime, client, entry = await linked_entry("YGRM")
    selector = _entity(hass, entry, "richmat_classic_hold")
    writing, settle = asyncio.Event(), asyncio.Event()

    async def write(_endpoint, packet, **_kwargs):
        if packet.hex() == "6e01002291":
            writing.set()
            await settle.wait()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        selection = asyncio.create_task(
            hass.services.async_call(
                "select",
                "select_option",
                {"entity_id": selector.entity_id, "option": "hold"},
                blocking=True,
            )
        )
        await writing.wait()
        active = runtime.command_scheduler.active
        assert active is not None
        stop = asyncio.create_task(
            hass.services.async_call(
                DOMAIN,
                "stop_all",
                {"device_id": selector.device_id},
                blocking=True,
            )
        )
        await active.context.cancel_event.wait()
        assert hass.states.get(selector.entity_id).state == "release"
        settle.set()
        await stop
        await selection
        await hass.async_block_till_done()
        assert hass.states.get(selector.entity_id).state == "hold"
        await _hold(hass, selector.device_id, 0.3, "richmat_classic_18_hold")
    assert _writes(client) == [
        "6e01002291",
        END,
        "6e010047b6",
        END,
        "6e01002e9d",
        "6e01002e9d",
        END,
    ]


@pytest.mark.parametrize("replacement", ("same_proxy", "different_proxy", "different_address"))
async def test_runtime_requires_same_proxy_and_peer_after_gatt_refresh(
    hass,
    mock_coordinator_connected,
    mock_establish_connection,
    enable_custom_integrations,
    replacement,
):
    cached, fresh = _client(_route(2)), _client(_route(0))
    for client in (cached, fresh):
        client._connected_scanner = SimpleNamespace(source="cached-proxy")
        client._backend = Mock(spec=ESPHomeClient)
        client._backend._feature_flags = (
            BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
        )
        client.clear_cache = AsyncMock(return_value=True)
        client.disconnect.side_effect = lambda client=client: setattr(client, "is_connected", False)
    if replacement == "different_proxy":
        fresh._connected_scanner.source = "other-proxy"
    elif replacement == "different_address":
        fresh.address = "AA:BB:CC:DD:EE:01"

    async def connect(*_args, **_kwargs):
        return fresh if mock_establish_connection.await_count == 2 else cached

    mock_establish_connection.side_effect = connect
    entry = _entry(hass, "B6RM")
    ready = await hass.config_entries.async_setup(entry.entry_id)
    assert ready is (replacement == "same_proxy")
    assert all(
        call.kwargs["use_services_cache"] is False
        for call in mock_establish_connection.await_args_list
    )
    cached.clear_cache.assert_awaited()
    cached.start_notify.assert_not_awaited()
    cached.write_gatt_char.assert_not_awaited()
    if not ready:
        fresh.start_notify.assert_not_awaited()
        fresh.write_gatt_char.assert_not_awaited()
        return

    await hass.async_block_till_done()
    up = _entity(hass, entry, "richmat_classic_4")
    with virtual_clock():
        await _hold(hass, up.device_id, 0.15)
    assert _writes(fresh) == ["6e02010071", HEAD_UP, END]
    assert all(
        call.args[0] is fresh.services[0].characteristics[0]
        for call in fresh.write_gatt_char.await_args_list
    )


@pytest.mark.parametrize("layout", axisdrive_profile.LAYOUTS)
async def test_every_layout_saves_aroma_after_the_accessory_report(layout):
    """The aroma page is a settings screen on every layout, opened by the bed's report."""
    client = _client(_route(0))
    ctrl, _ = _controller(client, layout)

    def reply(_, data, **kw):
        if data.hex() == "6e1a000088":
            _notify(client, "6e1a000189")

    with virtual_clock():
        await ctrl.start_notify()
        client.write_gatt_char.reset_mock()
        client.write_gatt_char.side_effect = reply
        await ctrl.async_execute_richmat_classic_request(Request("aroma", aroma_values=(10, 20, 3)))
    assert _writes(client) == ["6e1a000088", "6e1b000a93", "6e1c00149e", "6e1d00038e"]
