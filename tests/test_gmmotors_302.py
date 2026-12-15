"""GM Bed Control 3.0.2 frozen gestures, selectors and link state."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.const import BED_TYPE_GMMOTORS_302 as APP
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_bed_type, detect_bed_type_detailed
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.profiles import gmmotors_302 as app
from tests.entity_sends import layouts, wire_snapshot
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.test_generic_services import target
from tests.test_richmat_family_flow import setup_flow

VECTORS = json.loads((Path(__file__).parent / "fixtures/gmmotors_302.json").read_text())


async def bed(layout, route="p1"):
    ws = wire_snapshot()
    client = SimpleNamespace(
        services=ws.FakeServices(layouts()[f"{APP}:{route}"]),
        is_connected=True,
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(),
    )
    data = {"bed_type": APP, "protocol_variant": layout, "ble_device_name": layout}
    coordinator = ws.Coordinator(APP, layout, data, (2, 100))
    coordinator.client = client
    coordinator.save_app_state = Mock()
    state = {}
    coordinator.handle_controller_state_updates = lambda *updates: state.update(
        (update.key, update.value) for update in updates
    )
    controller = await create_controller(coordinator, APP, layout, client, device_name=layout)
    await controller.async_discover_capabilities()
    return controller, client, coordinator, state


def frames(client):
    writes = [call.args[1].hex() for call in client.write_gatt_char.await_args_list]
    client.write_gatt_char.reset_mock()
    return writes


@pytest.mark.parametrize(("column", "route"), enumerate(("p1", "p2")))
async def test_every_layout_exact_key_sequences(column, route):
    """Compare each numbered action separately, even when different inputs alias."""
    with virtual_clock():
        for model, rows in VECTORS.items():
            if not isinstance(rows, list):
                continue
            ctrl, client, _, _ = await bed(model, route)
            slot = 0
            for number, (mode, downs, up_mode, up) in enumerate(rows, 1):
                expected_up = [up[column]]
                if up_mode == 4 and not column:
                    expected_up.append("6e")
                if mode == 3:
                    slot += 1
                    await ctrl.program_memory_confirmed(slot)
                    assert frames(client) == [downs[0][column], *expected_up[1:]], (model, slot)
                    await ctrl.press(number)
                    assert frames(client) == expected_up, (model, number)
                    continue
                for branch, pair in enumerate(downs):
                    if pair[column] is None:
                        with raises_key("gmmotors_302_key"):
                            await ctrl.press(number)
                        assert not frames(client)
                        continue
                    if len(downs) > 1:
                        if model == "GVRM":
                            ctrl.select(branch)
                        elif model == "U3RM":
                            await ctrl.preset_memory((5, 3, 1)[branch])
                            frames(client)
                        elif model == "T1RM" and not branch:
                            ctrl.select(2)
                    await ctrl.press(number)
                    prefix = ["6d"] if mode == 7 else []
                    repeats = 2 if mode in (1, 7) else 1
                    assert frames(client) == prefix + [pair[column]] * repeats + expected_up, (
                        model,
                        number,
                        branch,
                    )
            assert ctrl.memory_slot_count == slot


def test_registered_prefixes_suggest_the_app_without_capturing_shared_names():
    for prefix in app.PREFIXES:
        info = SimpleNamespace(
            name="Display name",
            device=SimpleNamespace(name=prefix.lower() + "042"),
            service_uuids=[],
            manufacturer_data={},
            address="AA:BB:CC:DD:EE:FF",
            service_data={},
            source="test",
            connectable=True,
        )
        result = detect_bed_type_detailed(info)
        assert result.bed_type == APP or APP in (result.ambiguous_types or ()), prefix
        assert detect_bed_type(info) != APP, prefix
    assert len(app.PREFIXES) == 111 and len(app.LAYOUTS) == 108
    assert "TEST" not in app.PREFIXES
    assert app.prefix_key(" gmrm") not in app.PREFIXES


@pytest.mark.parametrize(
    ("name", "choice", "text", "expected"),
    [
        ("gMrM-42", "GMRM", "", "GMRM"),
        ("b6ruZZ", "B6RM", "", None),
        (" B6RU", "B6RU", "", None),
        ("TEST", "B8TT", "", None),
        ("QRRM", "V4RM", "", None),
        ("zrs0", "B9TT", "", "B9TT"),
        ("zrs1", "I5RM", "", "I5RM"),
        ("ZRS1", "B9TT", "", None),
        ("QRRM", "QRRM", "  gmrm secret", "GMRM"),
        ("QRRM", "QRRM_scan", "\tI4rm-more ", "I4RM"),
        ("QRRM", "QRRM_scan", "TEST", None),
        ("QRRM", "QRRM", " a2r ", None),
    ],
)
async def test_setup_stores_only_resolved_remote(hass, name, choice, text, expected):
    flow = setup_flow(hass, "V4RM-display", bed_type=APP)
    flow._discovery_info.device.name = name
    with patch.object(flow, "_async_finish_family_route", new=AsyncMock()) as finish:
        await flow.async_step_profile_questions()
        result = await flow.async_step_profile_questions(
            {"protocol_variant": choice, app.CODE: text}
        )
    if expected is None:
        finish.assert_not_awaited()
        assert result["errors"]
    else:
        finish.assert_awaited_once()
        assert resolve_profile_id(flow._manual_data) == f"{APP}:{expected}"
        assert app.CODE not in flow._manual_data


async def test_framed_subscription_and_exact_whole_value_dispatch():
    ctrl, client, _, state = await bed("B8TT", "p2")
    client.start_notify.side_effect = BleakError("no subscription")
    await ctrl.start_notify()
    assert not frames(client)
    client.start_notify.side_effect = None
    await ctrl.start_notify()
    await ctrl.async_resume_session()
    assert frames(client) == ["6e02010071"]
    sender, notify = client.start_notify.await_args.args
    key = ctrl.controller_state_binary_sensor_specs[0].state_key
    for value, result in VECTORS["replies"].items():
        state.clear()
        notify(sender, bytearray.fromhex(value))
        if result == "recognized_09":
            assert ctrl.protocol_diagnostics["status"] == 5
        if result.startswith("alarm_"):
            assert state == {key: result == "alarm_set"}
        else:
            assert not state
    ctrl.on_disconnect()
    notify(sender, bytearray.fromhex("6e07010177"))
    assert state[key] is None and ctrl.protocol_diagnostics["status"] is None


async def test_framed_without_notify_and_short_service_table():
    ctrl, client, _, _ = await bed("I4RM", "p2")
    ctrl.live().receive.properties.clear()
    await ctrl.start_notify()
    client.start_notify.assert_not_awaited()
    assert ctrl.alarm_capability is None
    with raises_key("gmmotors_302_alarm"):
        await ctrl.configure_alarm(AlarmRequest(enabled=False, reference_time=datetime.now(UTC)))
    assert frames(client) == []
    client.services = []
    with raises_key("gmmotors_302_gatt"):
        await ctrl.async_discover_capabilities()


async def test_memory_boundary_confirmation_and_one_shot_choice():
    ctrl, client, _, _ = await bed("B8TT")
    with virtual_clock() as clock:
        await ctrl.recall_memory(1, hold_ms=3000)
        assert frames(client) == ["45", "6e"]
        await ctrl.recall_memory(1, hold_ms=3100)
        assert frames(client) == ["6e"]
        with raises_key("gmmotors_302_key"):
            await ctrl.recall_memory(1, hold_ms=3200)
        with raises_key("button_confirmation_required"):
            await ctrl.program_memory(1)
        start = clock.now
        await ctrl.program_memory_confirmed(1)
        assert clock.now - start == pytest.approx(3.2)
        assert frames(client) == ["66", "6e"]
        ctrl, client, _, _ = await bed("T1RM")
        ctrl.select(2)
        await asyncio.sleep(4)
        await ctrl.press(1)
        assert frames(client) == ["2e", "6e"]


async def test_cancel_releases_only_on_starting_link():
    ctrl, client, coordinator, _ = await bed("ZRI0", "p2")
    with virtual_clock():
        client.write_gatt_char.side_effect = lambda *a, **kw: coordinator.cancel_command.set()
        await ctrl.hold_control("key_3", 5000)
        assert frames(client) == ["6e01002493", "6e01006edd"]
        coordinator.cancel_command.clear()
        replacement = SimpleNamespace(is_connected=True, write_gatt_char=AsyncMock())
        client.write_gatt_char.side_effect = lambda *a, **kw: setattr(
            coordinator, "client", replacement
        )
        with pytest.raises(ConnectionError):
            await ctrl.press(3)
        assert frames(client) == ["6e01002493"]
        replacement.write_gatt_char.assert_not_awaited()


async def test_te00_recording_does_not_move_until_play():
    ctrl, client, _, _ = await bed("TE00")
    await ctrl.recording("record")
    await ctrl.recording("head_up", 1)
    await ctrl.recording("flat", 0, 2)
    await ctrl.recording("finish")
    assert frames(client) == ["6e"]
    restored, client, _, _ = await bed("TE00")
    restored.restore_persisted_app_state(ctrl.persisted_app_state)
    with virtual_clock():
        await restored.recording("play", 3)
        sent = frames(client)
        assert sent[:20] == ["24"] * 20
        assert set(sent[21:]) == {"6e"}
        await restored.recording("stop")
        await restored.recording("clear")
        with raises_key("gmmotors_302_key"):
            await restored.recording("play", 3)


async def test_qr_can_open_a_registered_child_list(hass):
    flow = setup_flow(hass, "QRRM", bed_type=APP)
    flow._discovery_info.device.name = "QRRM"
    with patch.object(flow, "_async_finish_family_route", new=AsyncMock()) as finish:
        answers = {"protocol_variant": "QRRM_scan", app.CODE: " zrs0more "}
        await flow.async_step_profile_questions({**answers, app.CHILD: "I4RM"})
        finish.assert_not_awaited()
        await flow.async_step_profile_questions({**answers, app.CHILD: "B8TT"})
        finish.assert_awaited_once()
    assert resolve_profile_id(flow._manual_data) == f"{APP}:B8TT"
    assert app.CHILD not in flow._manual_data and app.CODE not in flow._manual_data


async def test_actions_check_layout_and_confirmation_before_writes(hass):
    from custom_components.adjustable_bed.services import async_register_services
    from tests.test_generic_services import select

    ctrl, client, _, _ = await bed("TE00")
    coordinator, _ = target(bed_type=APP)
    coordinator.capability_controller = ctrl

    async def execute(command, **kwargs):
        with virtual_clock():
            await command(ctrl)

    coordinator.async_execute_controller_command.side_effect = execute
    await async_register_services(hass)

    async def call(service="recording", **data):
        await hass.services.async_call(
            DOMAIN,
            f"{APP}_{service}",
            {"device_id": "bed", **data},
            blocking=True,
        )

    with patch("custom_components.adjustable_bed.services._resolve_sided_targets") as resolver:
        select(resolver, (coordinator, ctrl))
        for operation in ("record", "clear"):
            with raises_key("button_confirmation_required"):
                await call(operation=operation)
        coordinator.async_execute_controller_command.assert_not_awaited()
        await call(operation="record", confirmed=True)
        await call(operation="flat", duration=1)
        await call(operation="finish")
        coordinator.async_execute_controller_command.reset_mock()
        assert frames(client) == ["6e"]
        with raises_key("gmmotors_302_key"):
            await call(operation="play", duration=31)
        with raises_key("gmmotors_302_key"):
            await call("key", key=1)
        coordinator.async_execute_controller_command.assert_not_awaited()
        await call(operation="pause")
        assert not frames(client)
        ctrl, client, _, _ = await bed("BERM", "p2")
        coordinator.capability_controller = ctrl
        coordinator.async_execute_controller_command.reset_mock()
        with raises_key("held_controls_not_supported"):
            await hass.services.async_call(
                DOMAIN,
                "hold_control",
                {"device_id": "bed", "control": "key_1", "duration": 1},
                blocking=True,
            )
        coordinator.async_execute_controller_command.assert_not_awaited()
        ctrl, client, _, _ = await bed("B8TT", "p2")
        coordinator.capability_controller = ctrl
        await call("key", key=1)
        assert frames(client) == ["6e01002493", "6e01002493", "6e0100006f"]


@pytest.mark.parametrize("model", ["B8TT", "TE00"])
async def test_deadline_does_not_accumulate_ble_latency(model):
    ctrl, client, _, _ = await bed(model)
    if model == "TE00":
        await ctrl.recording("record")
        await ctrl.recording("head_up", 2)
        await ctrl.recording("finish")
        frames(client)

    with virtual_clock() as clock:
        starts = []

        async def slow_write(_characteristic, data, **kwargs):
            starts.append(clock.now)
            if data != b"n":
                await asyncio.sleep(0.2)

        client.write_gatt_char.side_effect = slow_write
        if model == "TE00":
            await ctrl.recording("play", 1)
        else:
            await ctrl.hold_control("key_1", 1000)
        # A submitted write settles, then cleanup runs without another poll delay.
        assert starts == pytest.approx([0, 0.3, 0.6, 0.9, 1.1])
        assert frames(client) == ["24"] * 4 + ["6e"]


@pytest.mark.parametrize("duration", [0, 1])
async def test_te00_resume_finishes_the_interrupted_tick(duration):
    ctrl, client, coordinator, _ = await bed("TE00")
    await ctrl.recording("record")
    await ctrl.recording("head_up", duration)
    await ctrl.recording("finish")
    frames(client)
    with virtual_clock():
        asyncio.get_running_loop().call_later(0.1, coordinator.cancel_command.set)
        await ctrl.recording("play", 3)
        assert frames(client) == ["24", "6e"]

    resumed, client, _, _ = await bed("TE00")
    resumed.restore_persisted_app_state(ctrl.persisted_app_state)
    with virtual_clock() as clock:
        writes = []

        async def observe(_characteristic, data, **kwargs):
            writes.append((clock.now, data))

        client.write_gatt_char.side_effect = observe
        await resumed.recording("play", duration + 1)
        assert writes[0] == (0, b"$")
        first_stop = next(at for at, data in writes if data == b"n")
        assert first_stop == pytest.approx(duration + 0.9)
        assert writes[-1][0] == pytest.approx(duration + 1)
        assert writes[-1][1] == b"n"


async def test_te00_slow_writes_do_not_shift_later_rows():
    ctrl, client, _, _ = await bed("TE00")
    for operation in ("record", "head_up", "head_down", "finish"):
        await ctrl.recording(operation)
    with virtual_clock() as clock:
        starts = []

        async def slow_write(_characteristic, data, **kwargs):
            if data == b"%":
                starts.append(clock.now)
            await asyncio.sleep(0.2)

        client.write_gatt_char.side_effect = slow_write
        await ctrl.recording("play", 3)
        # The first poll after the 2 s tick follows the intervening stop row.
        assert starts[0] == pytest.approx(2.1)


async def test_late_lane_cannot_admit_an_expired_movement():
    ctrl, client, _, _ = await bed("B8TT")
    with virtual_clock():
        async with ctrl.ble_lock:
            task = asyncio.create_task(ctrl.hold_control("key_1", 100))
            await asyncio.sleep(0.2)
        await task
    assert frames(client) == ["6e"]


async def test_named_controls_and_single_target_follow_the_remote():
    from custom_components.adjustable_bed.command_target import require_single_command_target
    from custom_components.adjustable_bed.pairing import standalone_only_app

    ctrl, client, _, _ = await bed("UNRM")
    assert not ctrl.motor_control_specs
    assert standalone_only_app(APP)
    with raises_key("single_command_target_required"):
        require_single_command_target(
            [SimpleNamespace(capability_controller=ctrl) for _ in range(2)]
        )
    with virtual_clock():
        await ctrl.press(18)
    assert frames(client) == ["3f", "3f", "6e"]


@pytest.mark.parametrize("route", ["p1", "p2"])
async def test_link_discovery_reconciles_text_only_controls(route):
    ctrl, _, coordinator, state = await bed("T1RM", route)
    coordinator.cache_capability_controller = Mock()
    await ctrl.async_on_connect(None)
    coordinator.cache_capability_controller.assert_called_once()
    assert ctrl.has_dynamic_controller_entities and ctrl.has_dynamic_buttons
    assert state["gmmotors_302_text_receiver"] is (route == "p1")
    assert ("gm_arm" in {s.key for s in ctrl.controller_button_specs}) is (route == "p1")


@pytest.mark.parametrize("name", [None, "", "TEST", " GMRM", "TFGMRM", "GMR", "GMRX", "GKRM"])
async def test_unregistered_device_names_cannot_use_a_display_name_or_saved_layout(name):
    from custom_components.adjustable_bed.discovery_hints import first_pass

    info = SimpleNamespace(
        name="V4RM", device=SimpleNamespace(name=name), service_uuids=[], manufacturer_data={}
    )
    assert not first_pass(info).name(APP)
    _, client, coordinator, _ = await bed("V4RM")
    with raises_key("gmmotors_302_layout"):
        await create_controller(coordinator, APP, "V4RM", client, device_name=name)
    assert not frames(client)


async def test_live_remote_must_match_the_selected_layout_or_its_parent():
    _, client, coordinator, _ = await bed("B8TT")
    for name in ("B8tt-01", "zRs0", "QRRM-1"):
        await create_controller(coordinator, APP, "B8TT", client, device_name=name)
    for name in ("B9TT", "zrs1", "b6ruZZ"):
        with raises_key("gmmotors_302_layout"):
            await create_controller(coordinator, APP, "B8TT", client, device_name=name)


@pytest.mark.parametrize("name", ["zR10-42", "TEST"])
async def test_manual_probe_rejects_the_wrong_remote_before_connecting(hass, name):
    from tests.test_config_flow import _fresh_gate

    flow = setup_flow(hass, bed_type=APP, protocol_variant="V4RM")
    flow._discovery_info = None
    flow._pending_entry = flow._manual_data
    flow._async_start_probe_operation()
    evidence, device = _fresh_gate("hci0", -50)
    device.name, device.address = name, flow._pending_entry["address"]
    with (
        patch(
            "custom_components.adjustable_bed.config_flow.async_wait_for_advertisement",
            return_value=(evidence, device),
        ),
        patch("bleak_retry_connector.establish_connection") as connect,
    ):
        flow.operation.result = await flow._async_probe_worker()
        form = await flow.async_step_verify_connection({"action": "finish"})
    connect.assert_not_called()
    if name == "TEST":
        assert form["reason"] == "gmmotors_302_receiver_mismatch"
    else:
        assert form["step_id"] == "profile_questions"
        assert form["errors"] == {"protocol_variant": "invalid_variant_for_bed_type"}
        assert flow._manual_data["ble_device_name"] == "ZR10"
        with patch.object(flow, "_async_finish_family_route", new=AsyncMock()) as finish:
            await flow.async_step_profile_questions({"protocol_variant": "ZR10"})
        finish.assert_awaited_once()
        assert flow._pending_entry["protocol_variant"] == "ZR10"


@pytest.mark.parametrize("route", ["p1", "p2"])
@pytest.mark.parametrize("notify", ["absent", "failed", "ready"])
async def test_session_writers_depend_on_discovery_and_subscription(route, notify):
    ctrl, client, coordinator, _ = await bed("IDRM", route)
    if notify == "absent":
        ctrl.live().receive.properties.clear()
    elif notify == "failed":
        client.start_notify.side_effect = BleakError("subscription refused")
    ready = ["6e02010071"] if notify == "ready" and route == "p2" else []
    await ctrl.async_on_connect(None)
    assert frames(client) == ready
    ctrl.on_disconnect()
    coordinator.last_connected = datetime.now(UTC)
    coordinator.last_disconnect_reason = "unexpected"
    await ctrl.async_discover_capabilities()
    await ctrl.async_on_connect(None)
    assert frames(client) == ready + (["6e03010072"] if route == "p2" else [])


@pytest.mark.parametrize("reason", ["idle_timeout", "connect_failed"])
async def test_reopening_or_retrying_startup_does_not_recover_a_lost_session(reason):
    ctrl, client, coordinator, _ = await bed("IDRM", "p2")
    coordinator.connection_generation = 2
    coordinator.last_disconnect_reason = reason
    if reason == "idle_timeout":
        coordinator.last_connected = datetime.now(UTC)
    await ctrl.async_on_connect(None)
    assert frames(client) == ["6e02010071"]


async def test_recovery_is_independent_of_a_refused_ready_write():
    ctrl, client, coordinator, _ = await bed("IDRM", "p2")
    coordinator.last_connected = datetime.now(UTC)
    coordinator.last_disconnect_reason = "unexpected"
    client.write_gatt_char.side_effect = [BleakError("refused"), None]
    await ctrl.async_on_connect(None)
    assert frames(client) == ["6e02010071", "6e03010072"]


async def alarm_bed(model="V4RM", route="p1"):
    ctrl, client, coordinator, state = await bed(model, route)
    await ctrl.start_notify()
    frames(client)
    sender, notify = client.start_notify.await_args.args

    def reply(data="6e09010078"):
        notify(sender, bytearray.fromhex(data))

    return ctrl, client, coordinator, state, reply


@pytest.mark.parametrize("route", ["p1", "p2"])
@pytest.mark.parametrize("model", VECTORS["alarms"])
async def test_set_alarm_action_matches_the_calendar_on_both_transports(hass, model, route):
    from custom_components.adjustable_bed.services import async_register_services

    await async_register_services(hass)
    ctrl, client, _, state, reply = await alarm_bed(model, route)
    coordinator, _ = target(bed_type=APP)
    coordinator.capability_controller = coordinator.controller = ctrl
    coordinator.is_connected = True

    async def execute(command, **kwargs):
        with virtual_clock():
            await command(ctrl)

    coordinator.async_execute_controller_command.side_effect = execute

    async def respond(char, data, **kwargs):
        assert char is ctrl.live().write and kwargs["response"] == (route == "p1")
        if data.hex() == "6e08010178":
            reply()

    client.write_gatt_char.side_effect = respond

    async def call(**data):
        await hass.services.async_call(
            DOMAIN, "set_alarm", {"device_id": "bed", **data}, blocking=True
        )

    with patch(
        "custom_components.adjustable_bed.services._resolve_sided_target",
        return_value=(coordinator, None),
    ):
        for now, at, wake, massage, _, low, high in VECTORS["alarms"][model]:
            start = datetime.fromisoformat(f"2026-01-01T{now}:38+00:00")
            with patch.object(dt_util, "now", return_value=start):
                await call(enabled=True, time=at, wake_action=wake, massage=massage)
            assert frames(client) == ["6e08010178", low, high]
        assert not state
        reply("6e07010177")
        await call(enabled=False)
        assert frames(client) == ["6e08010178", "6e05000073", "6e06000074"]
        assert state["gmmotors_302_alarm"] is True
        reply("6e07010278")
        assert state["gmmotors_302_alarm"] is False


async def test_alarm_preflight_rejects_unsupported_requests_before_probing(hass):
    from custom_components.adjustable_bed.services import async_register_services

    await async_register_services(hass)
    ctrl, client, _, _ = await bed("X1RM")
    coordinator, _ = target(bed_type=APP)
    coordinator.capability_controller = ctrl
    other, _ = target()
    selected = {"bed": coordinator, "other": other}
    with (
        patch(
            "custom_components.adjustable_bed.services._resolve_sided_target",
            side_effect=lambda _hass, key: (selected[key], None),
        ),
        patch.object(dt_util, "now", return_value=datetime(2026, 1, 1, 7, 55, tzinfo=UTC)),
    ):
        for fields, key in [
            ({"time": "07:55"}, "gmmotors_302_alarm_time"),
            ({"time": "07:55:01"}, "alarm_time_whole_minutes"),
            ({"wake_action": "tv"}, "alarm_wake_action_not_supported"),
            ({"wake_action": None}, "alarm_wake_action_required"),
            ({"massage": True}, "alarm_option_not_supported"),
            ({"slot": 1}, "alarm_option_not_supported"),
            ({"weekdays": ["monday"]}, "alarm_option_not_supported"),
            ({"device_id": ["bed", "other"]}, "single_command_target_required"),
            ({"side": "left"}, "side_not_supported"),
        ]:
            data = {
                "device_id": "bed",
                "enabled": True,
                "time": "08:00",
                "wake_action": "zero_g",
                **fields,
            }
            with raises_key(key):
                await hass.services.async_call(
                    DOMAIN,
                    "set_alarm",
                    {k: v for k, v in data.items() if v is not None},
                    blocking=True,
                )
        coordinator.capability_controller, *_ = await bed("B8TT", "p2")
        with raises_key("alarm_not_supported"):
            await hass.services.async_call(
                DOMAIN, "set_alarm", {"device_id": "bed", "enabled": False}, blocking=True
            )
    coordinator.async_execute_controller_command.assert_not_awaited()
    assert not frames(client)


@pytest.mark.parametrize("arrival", [4.89, 4.99])
async def test_alarm_support_poll_ends_before_the_last_sleep(arrival):
    ctrl, client, _, _, reply = await alarm_bed()
    request = AlarmRequest(enabled=False, reference_time=datetime.now(UTC))
    reply("6e0901007800")
    with virtual_clock() as clock:
        asyncio.get_running_loop().call_later(arrival, reply)
        if arrival > 4.9:
            with raises_key("gmmotors_302_alarm_unavailable"):
                await ctrl.configure_alarm(request)
            assert frames(client) == ["6e08010178"]
            assert clock.now == pytest.approx(5)
        else:
            await ctrl.configure_alarm(request)
            assert clock.now == pytest.approx(4.95)
            assert frames(client) == ["6e08010178", "6e05000073", "6e06000074"]


async def test_alarm_pair_uses_dispatch_minute_and_waits_after_first_return():
    ctrl, client, _, _, reply = await alarm_bed()
    start = datetime(2026, 1, 1, 23, 58, 59, tzinfo=UTC)
    alarm = AlarmRequest(enabled=True, hour=0, minute=4, wake_action="zero_g", reference_time=start)
    reply()  # Status 5 retained on the same subscription still admits this query.
    with virtual_clock() as clock:
        starts = []

        async def slow_write(*args, **kwargs):
            starts.append(clock.now)
            await asyncio.sleep(0.2)

        client.write_gatt_char.side_effect = slow_write
        with patch.object(dt_util, "now", return_value=start + timedelta(seconds=1)):
            await ctrl.configure_alarm(alarm)
        assert starts == pytest.approx([0, 0.2, 0.45])
        assert frames(client) == ["6e08010178", "6e05050078", "6e060045b9"]
        with (
            patch.object(dt_util, "now", return_value=start + timedelta(minutes=7)),
            raises_key("alarm_time_passed"),
        ):
            await ctrl.configure_alarm(alarm)
        assert frames(client) == ["6e08010178"]


async def test_failed_subscription_cannot_authorize_a_later_alarm():
    ctrl, client, coordinator, _ = await bed("IDRM")

    async def refused(sender, notify):
        notify(sender, bytearray.fromhex("6e09010078"))
        raise BleakError("subscription refused")

    client.start_notify.side_effect = refused
    await ctrl.start_notify()
    client.start_notify.side_effect = None
    await ctrl.start_notify()
    with virtual_clock() as clock:
        asyncio.get_running_loop().call_later(4.99, coordinator.cancel_command.set)
        await ctrl.configure_alarm(AlarmRequest(enabled=False, reference_time=datetime.now(UTC)))
        assert clock.now == pytest.approx(4.99)
        assert frames(client) == ["6e08010178"]


async def test_alarm_never_finishes_on_a_cancelled_or_replaced_link():
    ctrl, client, coordinator, _, reply = await alarm_bed()
    alarm = AlarmRequest(enabled=False, reference_time=datetime.now(UTC))
    reply()
    with virtual_clock():
        loop = asyncio.get_running_loop()
        loop.call_later(0.01, coordinator.cancel_command.set)
        await ctrl.configure_alarm(alarm)
        assert frames(client) == ["6e08010178", "6e05000073"]
        coordinator.cancel_command.clear()
        loop.call_later(0.02, ctrl.on_disconnect)
        with pytest.raises(ConnectionError):
            await ctrl.configure_alarm(alarm)
        assert frames(client) == ["6e08010178", "6e05000073"]
        await ctrl.async_discover_capabilities()
        await ctrl.start_notify()
        reply()  # The old handler has lost ownership.
        with raises_key("gmmotors_302_alarm_unavailable"):
            await ctrl.configure_alarm(alarm)
        assert frames(client) == ["6e08010178"]
