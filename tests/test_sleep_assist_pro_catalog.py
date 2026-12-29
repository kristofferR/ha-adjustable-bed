"""Sleep Assist Pro picker setup and the literal frames its controls expose."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak import BleakClient, BleakError
from dbus_fast import Message
from dbus_fast.constants import MessageType
from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER
from homeassistant.const import CONF_ADDRESS, CONF_NAME, STATE_UNAVAILABLE
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.codec import sleep_assist_pro, sleep_assistant
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.profiles import sleep_assist_pro as app
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.entity_sends import entity_sends, layouts, scenario
from tests.form_helpers import (
    answer_app,
    finish_new_bed,
    form_answers,
    past_fitting_apps,
    start_new_bed,
)
from tests.hold_lease_wire import _tool, virtual_clock
from tests.test_sleep_assist_pro import DEVICES, _p3_mock_native_bluez, _setup_native_pro

CATALOG = json.loads((Path(__file__).parent / "fixtures/sleep_assist_pro_catalog.json").read_text())
CASES = [
    (f"{release}:{row['id']}", route, row["remotes"][route], row["shortcuts"], row["motion"])
    for row in CATALOG["rows"]
    for release, field in (("1.1.3", "legacy"), ("1.2.0", "current"))
    for route in row[field]
] + [
    (
        f"bundled-1.1.3:{row['id']}" if legacy else row["id"],
        route,
        [
            [
                action
                for action in row["remote"]
                if not (legacy and row["id"] == "76" and action.startswith("lumbar_"))
            ],
            False,
            False,
        ],
        [],
        "aa0501090028003c08073c4155",
    )
    for row in CATALOG["bundled"]
    for route in ("p1", "p2")
    for legacy in (False, True)
]

SCENARIOS = {
    "p1": "sleep_assist_pro:p1:nordic",
    "p2": "sleep_assist_pro:model_64",
    "p3": "sleep_assist_pro",
    "p4": "sleep_assist_pro:p4",
    "p5": "sleep_assist_pro:p5:kspsbed",
}
_AXES = {
    "head": "head",
    "head_b": "side_b",
    "foot": "feet",
    "tilt": "tilt",
    "lumbar": "lumbar",
    "combined": "dawnhouse",
}
_RENAMED = {
    "zero_gravity": "zero_g",
    "music_preset": "music",
    "sleep_preset": "sleep_routine",
    "read": "relax",
    "massage_foot_up": "massage_feet_up",
    "massage_foot_down": "massage_feet_down",
    "massage_foot_toggle": "massage_feet_toggle",
    "bed_in": "dawnhouse",
    "bed_out": "dawnhouse",
}


def _controls(actions, *, current_bundle):
    controls = set()
    for action in actions:
        axis, _, direction = action.rpartition("_")
        if axis in _AXES and direction in ("up", "down"):
            controls.add(_AXES[axis])
        elif action != "lamp_toggle":
            key = _RENAMED.get(action, action)
            if current_bundle and key.endswith("_toggle"):
                key = key.removesuffix("_toggle") + "_up"
            controls.add(key)
    return controls


async def _picker(hass, route, key, **answers):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._finish_with_verify = AsyncMock(return_value={"type": "create_entry"})
    name = DEVICES[route]
    flow._discovery_info = SimpleNamespace(
        name=name,
        address="AA:BB:CC:DD:EE:FF",
        service_uuids=[],
        manufacturer_data={},
        service_data={},
    )
    form = await start_new_bed(flow, "discovered", const.BED_TYPE_SLEEP_ASSIST_PRO)
    fields = {const.CONF_BLE_DEVICE_NAME: name, app.CONF_MODEL: key, **answers}
    result = await flow.async_step_profile_questions(form["data_schema"](fields))
    assert (await finish_new_bed(flow, result))["type"] == "create_entry"
    return flow._finish_with_verify.call_args.args[0]


def _packets(sends, route):
    if route not in ("p4", "p5"):
        return {send.payload for send in sends}
    buffers = defaultdict(bytearray)
    packets = set()
    for send in sends:
        packet = buffers[send.source]
        packet.extend(send.payload)
        if packet.endswith(b"}"):
            message = json.loads(packet)
            assert (
                message.pop("dvid" if route == "p4" and "code" in message else "id")
                == DEVICES[route]
            )
            if message.get("type") == 12:
                assert type(message.pop("ts")) is int
            packets.add(json.dumps(message, sort_keys=True))
            packet.clear()
    return packets


def _expect(route, action):
    payload = bytes.fromhex(CATALOG["literals"][route.upper()][action])
    if route not in ("p4", "p5"):
        return payload
    message = json.loads(payload)
    message.pop("dvid" if route == "p4" else "id")
    message.pop("ts", None)
    return json.dumps(message, sort_keys=True)


def _remote_entity(domain, entity):
    if domain in ("cover", "light", "select"):
        return True
    if domain != "button":
        return False
    key = entity.unique_id.rsplit(":", 1)[-1]
    return key in {"preset_flat", "preset_zero_g", "toggle_light"} or (
        key.startswith("sleep_assist_pro_") and "refresh" not in key
    )


async def check_picker_reachability(hass, key, route, remote, shortcuts, motion):
    saved = await _picker(hass, route, key)
    profile = app.selected(saved)
    assert profile.route == route and profile.legacy == ("1.1.3" in key)
    assert profile.picker is not None
    actual_motion = profile.picker.motion
    assert actual_motion is not None
    assert sleep_assistant.bed_calibration(*actual_motion).hex() == motion
    remote_actions, rgb, dimmer = remote
    actions = set(remote_actions)
    if route == "p3":
        actions.discard("sleep_preset")
    for shortcut in shortcuts:
        if shortcut.startswith("massage_"):
            if not any(f"{shortcut}_{suffix}" in actions for suffix in ("up", "toggle")):
                actions.add(f"{shortcut}_toggle")
        elif shortcut == "music":
            actions.add("music_preset")
        else:
            actions.add(shortcut)
    controls = _controls(actions, current_bundle=key.isnumeric())
    if rgb:
        controls.add("rgb")
    if dimmer:
        controls.add("dimmer")
    assert profile.controls == controls
    assert profile.light == ("lamp_toggle" in actions)

    bed = scenario(SCENARIOS[route], entry_data=saved)
    if rgb:
        bed = scenario(
            SCENARIOS[route],
            entry_data=saved,
            receiver_options={
                **bed.receiver_options,
                "catalog_rgb": True,
            },
        )
    layout = deepcopy(layouts()[bed.layout_id])
    if route == "p5" and profile.legacy:
        layout["properties"][app.EE00.notify_uuid] = ["indicate"]
    lamp = bytes.fromhex("a50b0f025800000000000000010000000000")
    if route == "p3":
        warm = bytes.fromhex("8b00000218000001050205")
        lamp = bytes.fromhex("ddee0f01000000000000000000004000000000")
        before = (warm, lamp)
    else:
        before = (lamp,) if route in ("p1", "p2") else ()
    drive = await entity_sends(bed, layout=layout, before=before, only=_remote_entity)
    packets = _packets(drive.sends, route)
    assert not (
        missing := [action for action in sorted(actions) if _expect(route, action) not in packets]
    ), (missing, drive.failures, [send.source for send in drive.sends])


@pytest.mark.parametrize(
    ("route", "key"),
    [
        ("p1", "1.2.0:59"),
        ("p1", "1.1.3:90"),
        ("p2", "1.2.0:1"),
        ("p3", "1.2.0:25"),
        ("p4", "1.2.0:18"),
        ("p5", "bundled-1.1.3:76"),
    ],
)
def test_online_and_legacy_choices_reject_other_receivers(route, key):
    fields = {const.CONF_BLE_DEVICE_NAME: DEVICES[route], app.CONF_MODEL: key}
    with pytest.raises(ValueError, match=app.CONF_MODEL):
        app.selected(fields)


@pytest.mark.parametrize(
    ("route", "key", "supported"),
    [
        ("p1", "1.1.3:39", True),
        ("p2", "1.2.0:39", True),
        ("p3", "1.2.0:70", True),
        ("p4", "1.2.0:25", False),
        ("p5", "1.2.0:80", False),
    ],
)
async def test_catalog_motion_requires_explicit_setup_and_the_exact_ble_route(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    route,
    key,
    supported,
):
    model = key.split(":")[-1]
    row = next(row for row in CATALOG["rows"] if row["id"] == model)
    entry = await _setup_native_pro(hass, mock_bleak_client, route, [], saved={app.CONF_MODEL: key})
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    write = mock_bleak_client.write_gatt_char
    frame = bytes.fromhex(row["motion"])
    assert all(call.args[1] != frame for call in write.await_args_list)
    writes = []
    with virtual_clock() as clock:
        write.side_effect = lambda char, data, *, response: writes.append(
            (clock.time(), char.uuid, data)
        )

        async def apply(**fields):
            await hass.services.async_call(
                const.DOMAIN,
                "sleep_assist_pro_model_motion_parameters",
                {"device_id": device.id, **fields},
                blocking=True,
            )

        with pytest.raises(ServiceValidationError) as error:
            await apply()
        assert error.value.translation_key == "confirmation_required"
        if supported:
            start = clock.time()
            await apply(confirmed=True, enable_recording=True)
            assert writes == [
                (start, app.NORDIC_0001.write_uuid, frame),
                (pytest.approx(start + 0.9), app.NORDIC_0001.write_uuid, b"600473653D0185"),
            ]
        else:
            with pytest.raises(ServiceValidationError):
                await apply(confirmed=True, enable_recording=True)
            assert not writes
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("massage", "axes"),
    [
        (["m1", "m3", "m4"], {"head", "feet"}),
        (["m1", "m3", "m4", "m7"], set()),
        (["m1", "m3", "m4", "m5"], set()),
        (["m1", "m3", "m4", "m7", "m8"], {"head", "feet", "tilt", "lumbar"}),
    ],
)
async def test_manual_catalog_tags_keep_remote_motion_and_preset_order(hass, massage, axes):
    saved = await _picker(
        hass,
        "p3",
        app.TAG_LAYOUT,
        **{
            app.CONF_MODEL_TAGS: ["o7", "o3"],
            app.CONF_MASSAGE_TAGS: massage,
        },
    )
    profile = app.selected(saved)
    assert profile.picker is not None and profile.picker.presets == ("o7", "o3")
    assert profile.controls & {"head", "feet", "tilt", "lumbar", "side_b"} == axes
    assert {"flat", "zero_g", "relax"} <= profile.controls
    assert "sleep_routine" not in profile.controls
    assert not profile.firmware_gated


@pytest.mark.parametrize("route", ["p1", "p2", "p4", "p5"])
async def test_manual_layout_omits_only_the_unreachable_firmware_widget(hass, route):
    saved = await _picker(
        hass, route, app.TAG_LAYOUT, **{app.CONF_MODEL_TAGS: ["o1", "o7", "o3", "o4"]},
    )
    profile = app.selected(saved)
    assert "anti_snore" not in profile.controls
    assert not profile.firmware_gated
    assert {"sleep_routine", "relax", "tv"} <= profile.controls

    saved[app.CONF_MODEL_TAGS] = ["o3", "o7", "o1", "o4"]
    assert {"relax", "anti_snore"} <= app.selected(saved).controls


@pytest.mark.parametrize("source", [SOURCE_USER, SOURCE_RECONFIGURE])
async def test_managed_picker_validates_and_preserves_manual_tags(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, source,
):
    address = "AA:BB:CC:DD:EE:FF"
    client = mock_bleak_client
    flows = hass.config_entries.flow
    if source == SOURCE_USER:
        client.services = _tool().FakeServices(layouts()[scenario(SCENARIOS["p2"]).layout_id])
        form = await flows.async_init(const.DOMAIN, context={"source": SOURCE_USER})
        form = await flows.async_configure(form["flow_id"], {CONF_ADDRESS: "select_by_app"})
        form = await answer_app(hass, form, "Sleep Assist Pro")
        form = await flows.async_configure(form["flow_id"], {CONF_ADDRESS: address})
    else:
        entry = await _setup_native_pro(hass, client, "p2", [], saved={app.CONF_MODEL: "1.2.0:75"})
        form = await flows.async_init(
            const.DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
        )
        form = await past_fitting_apps(hass, form)
        if form["step_id"] == "reconfigure_bed_type":
            form = await flows.async_configure(
                form["flow_id"], {const.CONF_BED_TYPE: const.BED_TYPE_SLEEP_ASSIST_PRO},
            )

    fields = {
        const.CONF_BLE_DEVICE_NAME: DEVICES["p2"],
        const.CONF_PRODUCT_TYPE: "ErgoBalance 100",
        const.CONF_HAS_LIGHT: True,
        app.CONF_MODEL: app.TAG_LAYOUT,
        app.CONF_MODEL_TAGS: ["k1", "k3"],
        app.CONF_MASSAGE_TAGS: ["m5"],
        app.CONF_LEGACY: True,
        app.CONF_RGB: True,
    }
    flow_id = form["flow_id"]
    for field, invalid in ((app.CONF_MODEL_TAGS, ["o99"]), (app.CONF_MASSAGE_TAGS, ["m99"])):
        result = await flows.async_configure(flow_id, {**fields, field: invalid})
        assert result["errors"] == {field: "sleep_assist_pro_invalid_selection"}

    result = await flows.async_configure(flow_id, fields)
    if source == SOURCE_USER:
        assert result["step_id"] == "finish_settings"
        with patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=False):
            result = await flows.async_configure(flow_id, {CONF_NAME: "Bedroom"})
        assert result["type"] == "create_entry"
    else:
        if result.get("step_id") == "migration_confirm":
            result = await flows.async_configure(flow_id, {"action": "apply"})
        assert result["reason"] == "migration_applied"
    await hass.async_block_till_done()

    (entry,) = hass.config_entries.async_entries(const.DOMAIN)
    assert {key: entry.data[key] for key in fields} == fields
    runtime = entry_runtime(hass, entry.entry_id)
    assert await runtime.async_ensure_connected()
    assert runtime.controller.profile.controls == {"head", "flat", "massage_head_toggle", "rgb"}
    registry = er.async_get(hass)
    for domain, key in (("cover", "legs"), ("button", "preset_zero_g")):
        entity_id = registry.async_get_entity_id(domain, const.DOMAIN, f"{address}_{key}")
        state = hass.states.get(entity_id) if entity_id is not None else None
        assert state is None or state.state == STATE_UNAVAILABLE
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("route", ["p4", "p5"])
async def test_manual_dawnhouse_panel_sends_only_supported_controls(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, route,
):
    client = mock_bleak_client
    address = "AA:BB:CC:DD:EE:FF"
    entry = await _setup_native_pro(hass, client, route, [], saved={
        app.CONF_MODEL: app.TAG_LAYOUT,
        app.CONF_MODEL_TAGS: ["o1", "o5", "o6", "o3"],
        app.CONF_MASSAGE_TAGS: ["m11", "m2"],
        const.CONF_PRODUCT_TYPE: "Dawn House",
    })
    registry = er.async_get(hass)
    tx = app.TRANSPORTS[route][0].write_uuid
    with virtual_clock():
        for key, literal in (
            ("sleep_assist_pro_bed_in", "bed_in"),
            ("sleep_assist_pro_bed_out", "bed_out"),
            ("sleep_assist_pro_massage_all", "massage_all"),
            ("toggle_light", "lamp_toggle"),
        ):
            entity = registry.async_get_entity_id("button", const.DOMAIN, f"{address}_{key}")
            assert entity is not None and hass.states.get(entity).state != STATE_UNAVAILABLE
            client.write_gatt_char.reset_mock()
            await hass.services.async_call("button", "press", {"entity_id": entity}, blocking=True)
            packet = bytearray()
            for call in client.write_gatt_char.await_args_list:
                char, chunk = call.args
                assert char.uuid == tx and 1 <= len(chunk) <= 20
                packet.extend(chunk)
                if packet.endswith(b"}"):
                    break
            message = json.loads(packet)
            assert message.pop("dvid" if route == "p4" else "id") == DEVICES[route]
            if route == "p5":
                assert type(message.pop("ts")) is int
            assert json.dumps(message, sort_keys=True) == _expect(route, literal)
    for action in ("bed_up", "bed_down"):
        entity = registry.async_get_entity_id("button", const.DOMAIN, f"{address}_sleep_assist_pro_{action}")
        assert (entity is not None) == (route == "p4")
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("replacement", ["resubscribe", "failed_subscribe", "reconnect"])
async def test_p3_button_tracks_firmware_on_the_current_subscription(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, replacement,
):
    client = mock_bleak_client
    entry = await _setup_native_pro(hass, client, "p3", [], saved={
        app.CONF_MODEL: app.TAG_LAYOUT,
        app.CONF_MODEL_TAGS: ["o1", "o7", "o3", "o4"],
    })
    runtime = entry_runtime(hass, entry.entry_id)
    registry = er.async_get(hass)
    entity = registry.async_get_entity_id("button", const.DOMAIN, "AA:BB:CC:DD:EE:FF_sleep_assist_pro_anti_snore")
    assert entity is not None
    char, receive = client.start_notify.await_args.args
    assert hass.states.get(entity).state == STATE_UNAVAILABLE
    eligible = bytearray.fromhex("8b00000218000001050205")
    for payload in ("8b00000217000001050205", "8b00000218000001050204"):
        receive(char, bytearray.fromhex(payload))
        await hass.async_block_till_done()
        assert hass.states.get(entity).state == STATE_UNAVAILABLE

    receive(char, eligible)
    await hass.async_block_till_done()
    assert hass.states.get(entity).state != STATE_UNAVAILABLE
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call("button", "press", {"entity_id": entity}, blocking=True)
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        _expect("p3", "anti_snore"), bytes.fromhex("aa03000a00040100000000faf355"),
    ]

    receive(char, bytearray.fromhex("8b00000217000001050205"))
    await hass.async_block_till_done()
    assert hass.states.get(entity).state == STATE_UNAVAILABLE
    client.write_gatt_char.reset_mock()
    await hass.services.async_call("button", "press", {"entity_id": entity}, blocking=True)
    client.write_gatt_char.assert_not_awaited()

    receive(char, eligible)
    if replacement == "reconnect":
        assert await runtime.async_disconnect()
        assert await runtime.async_ensure_connected()
    else:
        await runtime.controller.stop_notify()
        assert hass.states.get(entity).state == STATE_UNAVAILABLE
        if replacement == "failed_subscribe":
            async def fail_after_report(sender, callback):
                callback(sender, eligible)
                raise BleakError("Subscription failed after the firmware report")

            subscribe = client.start_notify.side_effect
            client.start_notify.side_effect = fail_after_report
            try:
                with pytest.raises(BleakError, match="Subscription failed"):
                    await runtime.controller.start_notify()
            finally:
                client.start_notify.side_effect = subscribe
            assert hass.states.get(entity).state == STATE_UNAVAILABLE
        await runtime.controller.start_notify()
    new_char, new_receive = client.start_notify.await_args.args
    receive(char, eligible)
    await hass.async_block_till_done()
    assert hass.states.get(entity).state == STATE_UNAVAILABLE
    client.write_gatt_char.reset_mock()
    await hass.services.async_call("button", "press", {"entity_id": entity}, blocking=True)
    client.write_gatt_char.assert_not_awaited()
    new_receive(new_char, eligible)
    await hass.async_block_till_done()
    assert hass.states.get(entity).state != STATE_UNAVAILABLE
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("busy_writer", [False, True], ids=["during_press_delay", "at_gatt_lock"])
async def test_p3_preset_withdrawn_before_first_write(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, busy_writer,
):
    client = mock_bleak_client
    entry = await _setup_native_pro(hass, client, "p3", [], saved={
        app.CONF_MODEL: app.TAG_LAYOUT,
        app.CONF_MODEL_TAGS: ["o1", "o7", "o3", "o4"],
    })
    controller = entry_runtime(hass, entry.entry_id).controller
    entity = er.async_get(hass).async_get_entity_id(
        "button", const.DOMAIN, "AA:BB:CC:DD:EE:FF_sleep_assist_pro_anti_snore",
    )
    assert entity is not None
    char, receive = client.start_notify.await_args.args
    receive(char, bytearray.fromhex("8b00000218000001050205"))
    assert hass.states.get(entity).state != STATE_UNAVAILABLE
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        async with controller._ble_lock if busy_writer else nullcontext():
            press = asyncio.create_task(
                hass.services.async_call("button", "press", {"entity_id": entity}, blocking=True)
            )
            await asyncio.sleep(0.25 if busy_writer else 0.1)
            assert not press.done()
            client.write_gatt_char.assert_not_awaited()
            receive(char, bytearray.fromhex("8b00000217000001050205"))
        with pytest.raises(ServiceValidationError) as error:
            await press
    assert error.value.translation_key == "sleep_assist_pro_control_unavailable"
    client.write_gatt_char.assert_not_awaited()
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("interruption", ["firmware", "lease", "resubscribe"])
async def test_p3_held_preset_releases_after_losing_eligibility(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, interruption,
):
    client = mock_bleak_client
    entry = await _setup_native_pro(hass, client, "p3", [], saved={
        app.CONF_MODEL: app.TAG_LAYOUT,
        app.CONF_MODEL_TAGS: ["o1", "o7", "o3", "o4"],
    })
    controller = entry_runtime(hass, entry.entry_id).controller
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    char, receive = client.start_notify.await_args.args
    eligible = bytearray.fromhex("8b00000218000001050205")
    receive(char, eligible)
    client.write_gatt_char.reset_mock()
    first_frame = asyncio.Event()
    writes = []

    with virtual_clock() as clock:
        def record(char, frame, *, response):
            writes.append((round(clock.time() * 1000), char.uuid, frame))
            first_frame.set()

        client.write_gatt_char.side_effect = record
        data = {"device_id": device.id, "control": "anti_snore", "duration": 0.65}
        if interruption == "lease":
            data.update(hold_owner="dashboard", hold_generation=1)
        hold = asyncio.create_task(
            hass.services.async_call(const.DOMAIN, "hold_control", data, blocking=True)
        )
        await first_frame.wait()
        if interruption == "resubscribe":
            await controller.stop_notify()
            await controller.start_notify()
            new_char, new_receive = client.start_notify.await_args.args
            new_receive(new_char, eligible)
        else:
            receive(char, bytearray.fromhex("8b00000217000001050205"))
        with pytest.raises(ServiceValidationError) as error:
            await hold

    assert error.value.translation_key == "sleep_assist_pro_control_unavailable"
    start, tx, frame = writes[0]
    assert (tx, frame) == (app.NORDIC_0001.write_uuid, _expect("p3", "anti_snore"))
    neutral = bytes.fromhex("aa03000a00040100000000faf355")
    assert writes[1:] == [(start + 1000, tx, neutral), (start + 1500, tx, neutral)]
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(("held", "firmware_lost"), [(False, False), (False, True), (True, True)])
async def test_p3_firmware_preset_rechecks_native_bluez_busy_retry(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, held, firmware_lost,
):
    client = mock_bleak_client
    entry = await _setup_native_pro(hass, client, "p3", [], saved={
        app.CONF_MODEL: app.TAG_LAYOUT,
        app.CONF_MODEL_TAGS: ["o1", "o7", "o3", "o4"],
    })
    char, receive = client.start_notify.await_args.args
    receive(char, bytearray.fromhex("8b00000218000001050205"))
    entity = er.async_get(hass).async_get_entity_id(
        "button", const.DOMAIN, "AA:BB:CC:DD:EE:FF_sleep_assist_pro_anti_snore",
    )
    assert entity is not None
    preset = _expect("p3", "anti_snore")
    neutral = bytes.fromhex("aa03000a00040100000000faf355")
    writes = []

    async def reply(message):
        frame, _ = message.body
        writes.append(frame)
        if frame == preset and writes.count(preset) == (2 if held else 1):
            if firmware_lost:
                asyncio.get_running_loop().call_later(
                    0.001, receive, char, bytearray.fromhex("8b00000217000001050205"),
                )
            return Message(message_type=MessageType.ERROR, reply_serial=1, error_name="org.bluez.Error.InProgress")
        return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

    _p3_mock_native_bluez(client, reply)
    if held:
        (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        command = hass.services.async_call(
            const.DOMAIN, "hold_control",
            {"device_id": device.id, "control": "anti_snore", "duration": 0.65},
            blocking=True,
        )
    else:
        command = hass.services.async_call("button", "press", {"entity_id": entity}, blocking=True)
    with virtual_clock():
        if firmware_lost:
            with pytest.raises(ServiceValidationError) as error:
                await command
            assert error.value.translation_key == "sleep_assist_pro_control_unavailable"
            assert writes == ([preset, preset, neutral, neutral] if held else [preset])
        else:
            await command
            assert writes == [preset, preset, neutral]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_catalog_dimmer_requires_feedback_and_uses_the_two_distinct_reads(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
):
    client = mock_bleak_client
    entry = await _setup_native_pro(hass, client, "p3", [], saved={app.CONF_MODEL: "1.2.0:1"})
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    (dimmer,) = [entity.entity_id for entity in entities if entity.domain == "number"]
    char, receive = client.start_notify.await_args.args
    off = bytearray.fromhex("ddee0f01000000000000000000000000000000")
    on = bytearray(off)
    on[14] = 0x40
    brightness = bytes.fromhex(CATALOG["lighting"]["P3_dimmer_min_ui_13"])
    query = bytes.fromhex(CATALOG["lighting"]["P3_dimmer_brightness_query"])
    followup = bytes.fromhex(CATALOG["lighting"]["P3_dimmer_200ms_status_via_notify"])
    assert brightness != query != followup
    assert query in [call.args[1] for call in client.write_gatt_char.await_args_list]
    writes = []
    with virtual_clock() as clock:
        client.write_gatt_char.side_effect = lambda _char, data, *, response: writes.append(
            (clock.time(), data)
        )
        receive(char, on)
        start = clock.time()
        await hass.services.async_call(
            "number", "set_value", {"entity_id": dimmer, "value": 13}, blocking=True
        )
        assert writes == [(start, brightness), (pytest.approx(start + 0.2), followup)]
        receive(char, off)
        writes.clear()
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                "number", "set_value", {"entity_id": dimmer, "value": 13}, blocking=True
            )
        assert all(frame != brightness for _, frame in writes)
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("later_path", ["ffe5", "replaced", "nordic"])
async def test_motion_parameters_check_all_receivers_before_the_first_write(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    mock_establish_connection,
    enable_custom_integrations,
    later_path,
):
    first_client = mock_bleak_client
    second_client = MagicMock(spec=BleakClient, is_connected=True)
    first = await _setup_native_pro(hass, first_client, "p3", ["head"])
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = second_client
    second = await _setup_native_pro(
        hass,
        second_client,
        "p2",
        ["head"],
        saved={CONF_ADDRESS: "AA:BB:CC:DD:EE:02"},
        transport=app.FFE5 if later_path == "ffe5" else app.NORDIC_0001,
    )
    registry = dr.async_get(hass)
    devices = [
        dr.async_entries_for_config_entry(registry, entry.entry_id)[0].id
        for entry in (first, second)
    ]
    first_client.write_gatt_char.reset_mock()
    second_client.write_gatt_char.reset_mock()
    writer = entry_runtime(hass, first.entry_id).controller
    later = entry_runtime(hass, second.entry_id).controller
    send = writer._send_subscription_frame

    async def replace_later_subscription(*args, **kwargs):
        await later.stop_notify()
        await later.start_notify()
        return await send(*args, **kwargs)

    async def apply():
        await hass.services.async_call(
            const.DOMAIN,
            "sleep_assist_pro_motion_parameters",
            {
                "device_id": devices,
                "lift_time": 40,
                "lift_speed": 60,
                "down_time": 1800,
                "down_speed": 60,
                "confirmed": True,
            },
            blocking=True,
        )

    if later_path == "nordic":
        await apply()
        for client in (first_client, second_client):
            frame = sleep_assistant.bed_calibration(40, 60, 1800, 60)
            client.write_gatt_char.assert_awaited_once()
            assert client.write_gatt_char.await_args.args[1] == frame
    else:
        with (
            patch.object(
                writer,
                "_send_subscription_frame",
                replace_later_subscription if later_path == "replaced" else send,
            ),
            pytest.raises(ServiceValidationError),
        ):
            await apply()
        first_client.write_gatt_char.assert_not_awaited()
        second_client.write_gatt_char.assert_not_awaited()
    assert await hass.config_entries.async_unload(second.entry_id)
    assert await hass.config_entries.async_unload(first.entry_id)


async def test_picker_accepts_a_corrected_id_and_model_in_the_same_setup_form(hass):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._finish_with_verify = AsyncMock(return_value={"type": "create_entry"})
    flow._discovery_info = SimpleNamespace(
        name=DEVICES["p3"],
        address="AA:BB:CC:DD:EE:FF",
        service_uuids=[],
        manufacturer_data={},
        service_data={},
    )
    form = await start_new_bed(flow, "discovered", const.BED_TYPE_SLEEP_ASSIST_PRO)
    corrected = {const.CONF_BLE_DEVICE_NAME: DEVICES["p4"], app.CONF_MODEL: "1.2.0:25"}
    checked = form["data_schema"](corrected)
    result = await flow.async_step_profile_questions(checked)
    assert (await finish_new_bed(flow, result))["type"] == "create_entry"
    assert app.selected(flow._finish_with_verify.call_args.args[0]).controls >= {"dawnhouse"}


async def test_picker_configure_admits_the_corrected_id_and_model(hass, enable_custom_integrations):
    from pytest_homeassistant.common import MockConfigEntry

    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
            const.CONF_BED_TYPE: const.BED_TYPE_SLEEP_ASSIST_PRO,
            const.CONF_BLE_DEVICE_NAME: DEVICES["p3"],
            app.CONF_MODEL: "1.2.0:18",
        },
    )
    entry.add_to_hass(hass)
    manager = hass.config_entries.options
    menu = await manager.async_init(entry.entry_id)
    form = await manager.async_configure(menu["flow_id"], {"next_step_id": "settings"})
    answers = {
        **form_answers(form),
        const.CONF_BLE_DEVICE_NAME: DEVICES["p4"],
        app.CONF_MODEL: "1.2.0:25",
    }
    incompatible = await manager.async_configure(
        form["flow_id"], {**answers, app.CONF_MODEL: "1.2.0:18"}
    )
    assert incompatible["errors"] == {app.CONF_MODEL: "sleep_assist_pro_invalid_selection"}
    assert entry.data[const.CONF_BLE_DEVICE_NAME] == DEVICES["p3"]
    assert entry.data[app.CONF_MODEL] == "1.2.0:18"
    result = await manager.async_configure(form["flow_id"], answers)
    assert result["type"] == "create_entry"
    assert entry.data[const.CONF_BLE_DEVICE_NAME] == DEVICES["p4"]
    assert entry.data[app.CONF_MODEL] == "1.2.0:25"


async def test_p3_model_18_keeps_sleep_feedback_without_a_movement_button(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
):
    entry = await _setup_native_pro(
        hass, mock_bleak_client, "p3", [], saved={app.CONF_MODEL: "1.2.0:18"}
    )
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    state = [
        entity.domain
        for entity in entities
        if entity.unique_id.endswith("_sleep_assist_pro_sleep_routine")
    ]
    assert state == ["binary_sensor"]
    assert sleep_assist_pro.key("p3", 0x40000000).hex() == CATALOG["literals"]["P3"]["sleep_preset"]
    controller = entry_runtime(hass, entry.entry_id).controller
    mock_bleak_client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError):
        await controller.run_action("sleep_routine")
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    assert await hass.config_entries.async_unload(entry.entry_id)
