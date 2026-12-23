"""Neuma setup, chamber selection and untagged pressure and completion replies."""

import asyncio
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.codec import neuma as wire
from custom_components.adjustable_bed.command_scheduler import CommandIntent, DeviceCommandScheduler
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.number import AdjustableBedControllerNumber
from custom_components.adjustable_bed.profiles.neuma import NEUMA
from custom_components.adjustable_bed.sensor import AdjustableBedControllerStateSensor
from scripts import wire_contract, wire_store
from scripts.wire_snapshot import FakeServices
from tests.entity_sends import _Runtime, layouts
from tests.hold_lease_wire import virtual_clock
from tests.neuma_vectors import FIRMNESS, QUERIES, READ, RESTRICTED, SERVICE, TIMERS, WRITE
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_detection import _make_service_info
from tests.test_okin_family_flow import ADDRESS, finish_check
from tests.test_vibradorm_family_flow import bluetooth_patches


def test_discovery_requires_both_signals_with_platform_name_first():
    info = _make_service_info("Neuma 123", service_uuids=[SERVICE.upper()])
    info.advertisement.local_name = "Neuma ABC"
    assert detect_new_bed(info).bed_type == "neuma"
    for name in ("neuma", "XNeuma", "Duroflex Wave", "Other"):
        info.device.name = name
        assert detect_new_bed(info).bed_type != "neuma"
    info.device.name = ""
    assert detect_new_bed(info).bed_type == "neuma"
    info.service_uuids = []
    assert detect_new_bed(info).bed_type != "neuma"


@pytest.mark.parametrize("size", ["queen", "king"])
@pytest.mark.parametrize("missing", [None, "name", "write", "read"])
async def test_setup_checks_roles_without_operating(
    hass, enable_custom_integrations, size, missing
):
    client = SimpleNamespace(
        address=ADDRESS,
        is_connected=True,
        services=FakeServices(layouts()["neuma"]),
        write_gatt_char=AsyncMock(),
        read_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        disconnect=AsyncMock(side_effect=lambda: setattr(client, "is_connected", False)),
    )
    info = _make_service_info("Neuma", ADDRESS, [SERVICE])
    if missing == "name":
        info.device.name = "Other"
    elif missing:
        char = client.services.get_characteristic(WRITE if missing == "write" else READ)
        char.properties = ["write-without-response"]
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        establish = bluetooth_patches(stack, client)
        stack.enter_context(patch.object(bluetooth, "async_last_service_info", return_value=info))
        flow = (await manager.async_init(const.DOMAIN, context={"source": "user"}))["flow_id"]
        await manager.async_configure(flow, {CONF_ADDRESS: "select_by_app"})
        await manager.async_configure(flow, {const.CONF_BED_TYPE: "Neuma By Duroflex"})
        form = await manager.async_configure(flow, {CONF_ADDRESS: ADDRESS})
        assert form["step_id"] == "profile_questions"
        result = await manager.async_configure(flow, {const.CONF_PRODUCT_TYPE: size})
        assert result["step_id"] == "finish_settings"
        result = await finish_check(hass, await manager.async_configure(flow, {CONF_NAME: "Bed"}))
        assert result["step_id"] == "verify_connection"
        assert establish.await_args.kwargs["use_services_cache"] is False
        client.write_gatt_char.assert_not_awaited()
        client.read_gatt_char.assert_not_awaited()
        client.start_notify.assert_not_awaited()
        if missing:
            assert set(result["data_schema"].schema["action"].config["options"]) == {
                "retry",
                "change_app",
            }
            manager.async_abort(flow)
        else:
            saved = await manager.async_configure(flow, {})
            assert saved["type"] == FlowResultType.CREATE_ENTRY
            assert saved["data"][const.CONF_BED_TYPE] == "neuma"
            assert saved["data"][const.CONF_PRODUCT_TYPE] == size


def test_frame_and_scalar_vectors():
    for side, values in FIRMNESS.items():
        assert [wire.firmness(side, level) for level in range(10, 101, 10)] == [
            bytes([value]) for value in values
        ]
        assert (wire.PRESSURE[side], wire.STATUS[side], bytes([wire.COMPLETE[side]])) == QUERIES[
            side
        ]
    for level in (0, 11, 110):
        with pytest.raises(ValueError):
            wire.firmness("left", level)
    for raw, expected in (
        ("32ff", 50),
        ("64", 100),
        ("3c64", 60),
        ("", None),
        ("63", None),
        ("6e", None),
        ("8c", None),
        ("b4", None),
    ):
        assert wire.pressure(bytes.fromhex(raw)) == expected
    for old, new, size, seconds in TIMERS:
        assert NEUMA.duration(old, new, size) == seconds


async def connected(size, replies, state=None, *, prior_stop=False):
    owner = _FactoryCoordinator()
    if prior_stop:
        owner.cancel_command.set()
    owner.entry.data.update(bed_type="neuma", product_type=size)
    owner.bed_type = "neuma"
    owner.position_data = {}
    owner.record_command_trace = Mock()
    owner.save_app_state = Mock()
    client = owner.client = SimpleNamespace(
        address=owner.address,
        is_connected=True,
        services=FakeServices(layouts()["neuma"]),
        write_gatt_char=AsyncMock(),
        read_gatt_char=AsyncMock(side_effect=replies),
    )
    ctrl = owner.controller = await create_controller(owner, "neuma", None, client)
    runtime = _Runtime(ctrl)
    ctrl.restore_persisted_app_state(state or {})
    await ctrl.async_on_connect(
        SimpleNamespace(
            address=owner.address,
            client=client,
            is_current=lambda: owner.client is client and client.is_connected,
        )
    )
    return SimpleNamespace(
        ctrl=ctrl,
        owner=owner,
        client=client,
        numbers={
            n.key: AdjustableBedControllerNumber(runtime, n) for n in ctrl.controller_number_specs
        },
        buttons={b.key: ControllerActionButton(runtime, b) for b in ctrl.controller_button_specs},
        sensors={
            s.key: AdjustableBedControllerStateSensor(runtime, s)
            for s in ctrl.controller_state_sensor_specs
        },
    )


def writes(bed):
    return [call.args[1] for call in bed.client.write_gatt_char.await_args_list]


@pytest.mark.parametrize("side", ("left", "right"))
async def test_apply_and_recall_all_levels_require_intent(side):
    _, status, done = QUERIES[side]
    with virtual_clock():
        for level, op in enumerate(FIRMNESS[side], 1):
            value = level * 10
            for action in ("apply", "recall"):
                initial = b"\x64" if value != 100 else b"\x0a"
                bed = await connected("queen", [initial] * 10 + [done] * 11, {side: value})
                key = f"neuma_{side}_"
                button = bed.buttons[key + action]
                target = bed.numbers[key + "target"]
                pressure = bed.sensors[key + "pressure"]
                assert pressure.native_value == initial[0] and target.native_value is None
                bed.client.write_gatt_char.reset_mock()
                if action == "apply":
                    await target.async_set_native_value(value)
                    assert target.native_value == value and pressure.native_value == initial[0]
                with pytest.raises(ServiceValidationError):
                    await button.async_press()
                assert not writes(bed)
                await button.async_press_confirmed(True)
                assert writes(bed) == [bytes([op])] + [status] * 11
                assert target.native_value == value and pressure.native_value is None
                assert bed.sensors[key + "adjustment"].native_value == "confirmed"


async def test_last_failed_pressure_drops_earlier_and_other_chamber_values():
    with virtual_clock():
        bed = await connected("king", [b"\x3c\xff"] * 5 + [b"\x32"] * 4 + [BleakError()])
        assert writes(bed) == [b"\x1b"] * 5 + [b"\x1c"] * 5
        assert bed.sensors["neuma_left_pressure"].native_value == 60
        assert bed.sensors["neuma_right_pressure"].native_value is None
        with pytest.raises(ServiceValidationError):
            await bed.buttons["neuma_right_save"].async_press_confirmed(True)
        await bed.buttons["neuma_left_save"].async_press_confirmed(True)
        assert bed.ctrl.persisted_app_state == {"left": 60}
        assert len(writes(bed)) == 10
        await bed.numbers["neuma_left_target"].async_set_native_value(10)
        with pytest.raises(ServiceValidationError):
            await bed.buttons["neuma_left_save"].async_press_confirmed(True)
        assert bed.sensors["neuma_left_favorite"].native_value == 60


@pytest.mark.parametrize(("size", "duration"), [("queen", 52), ("king", 68)])
async def test_deadline_is_only_an_estimate_even_after_stale_or_wrong_side_completion(
    size, duration
):
    with virtual_clock():
        bed = await connected(
            size, [b"\x3c"] * 10 + [b"\xb4"] * 10 + [BleakError()] + [b"\x8c"] * 50
        )
        await bed.numbers["neuma_right_target"].async_set_native_value(50)
        start = asyncio.get_running_loop().time()
        await bed.buttons["neuma_right_apply"].async_press_confirmed(True)
        assert asyncio.get_running_loop().time() - start == pytest.approx(duration)
        assert bed.sensors["neuma_right_adjustment"].native_value == "estimated"
        assert bed.sensors["neuma_right_pressure"].native_value is None
        assert writes(bed)[10] == b"\x13"
        assert set(writes(bed)[11:]) == {b"\x1e"}
        await bed.numbers["neuma_right_target"].async_set_native_value(70)
        assert bed.sensors["neuma_right_adjustment"].native_value is None


async def test_cancelled_recall_keeps_delivered_target_and_blocks_both_sides_until_deadline():
    with (
        virtual_clock() as clock,
        patch("custom_components.adjustable_bed.beds.neuma.time", clock.time),
    ):
        bed = await connected("queen", [b"\x3c"] * 10, {"left": 20, "neuma_left_target": 70})

        async def recall(context):
            bed.owner.cancel_command = context.cancel_event
            bed.client.write_gatt_char.side_effect = lambda *a, **kw: context.cancel_event.set()
            await bed.buttons["neuma_left_recall"].async_press_confirmed(True)

        start = clock.time()
        await DeviceCommandScheduler("neuma").execute(CommandIntent(recall))
        assert writes(bed)[10:] == [b"\x04"]
        assert bed.sensors["neuma_left_adjustment"].native_value == "interrupted"
        assert bed.numbers["neuma_left_target"].native_value == 20
        state = bed.ctrl.persisted_app_state
        assert state["neuma_left_target"] == 20
        bed.ctrl.on_disconnect()
        new = await connected("queen", [b"\x3c"] * 15 + [b"\xb4"] * 11, state, prior_stop=True)
        assert len(writes(new)) == 10
        new.owner.cancel_command.clear()
        await new.numbers["neuma_right_target"].async_set_native_value(10)
        with pytest.raises(ServiceValidationError) as error:
            await new.buttons["neuma_right_apply"].async_press_confirmed(True)
        assert error.value.translation_key == "neuma_busy"
        assert len(writes(new)) == 10
        clock.advance_to(start + 130)
        await new.buttons["neuma_right_apply"].async_press_confirmed(True)
        assert writes(new)[10:16] == [b"\x1c"] * 5 + [b"\x0f"]


@pytest.mark.parametrize("replaced", [False, True])
async def test_disconnected_recall_saves_only_while_it_owns_the_slot(replaced):
    with virtual_clock():
        state = {"left": 20, "neuma_left_target": 70}
        bed = await connected("queen", [b"\x3c"] * 10, state)
        bed.owner.save_app_state.side_effect = lambda ctrl: state.update(ctrl.persisted_app_state)

        async def disconnect(*args, **kwargs):
            bed.ctrl.on_disconnect()
            bed.owner.controller = None
            if replaced:
                bed.ctrl.on_app_state_replaced()

        bed.client.write_gatt_char.side_effect = disconnect
        with pytest.raises(BedNotConnectedError):
            await bed.buttons["neuma_left_recall"].async_press_confirmed(True)
        assert writes(bed)[10:] == [b"\x04"]
        assert state["neuma_left_target"] == (70 if replaced else 20)


@pytest.mark.parametrize("end", ["timeout", "deadline", "stop"])
async def test_unsettled_read_requires_a_new_link(end):
    with virtual_clock():
        bed = await connected("queen", [b"\x3c"] * 10)

        start = asyncio.get_running_loop().time()

        async def delayed(_char):
            if end == "stop":
                bed.owner.cancel_command.set()
            if end != "deadline" or asyncio.get_running_loop().time() - start > 40:
                await asyncio.sleep(16)
            return b"\x3c"

        bed.client.read_gatt_char.side_effect = delayed
        if end == "deadline":
            await bed.numbers["neuma_left_target"].async_set_native_value(50)
            await bed.buttons["neuma_left_apply"].async_press_confirmed(True)
            assert bed.sensors["neuma_left_adjustment"].native_value == "estimated"
        else:
            with pytest.raises(asyncio.CancelledError if end == "stop" else TimeoutError):
                await bed.ctrl.refresh()
            bed.owner.cancel_command.clear()
        assert bed.ctrl.requires_connection_reset
        before = writes(bed)
        with pytest.raises(BedNotConnectedError):
            await bed.ctrl.refresh()
        assert writes(bed) == before


async def test_late_reply_cannot_confirm_a_replacement_link():
    with virtual_clock():
        bed = await connected("king", [b"\x32"] * 10)
        calls = 0

        async def stale(_char):
            nonlocal calls
            calls += 1
            if calls == 11:
                bed.ctrl.on_disconnect()
                bed.owner.client = Mock(is_connected=True)
            return b"\x8c"

        bed.client.read_gatt_char.side_effect = stale
        await bed.numbers["neuma_left_target"].async_set_native_value(10)
        with pytest.raises(BedNotConnectedError):
            await bed.buttons["neuma_left_apply"].async_press_confirmed(True)
        assert bed.sensors["neuma_left_adjustment"].native_value is None
        bed.owner.client.write_gatt_char.assert_not_called()


@pytest.mark.parametrize("instant", [0, 1])
def test_full_user_wire_never_runs_maintenance(instant):
    data = wire_store.load(family="neuma")
    for case in data["scenarios"].values():
        wire_store.require_full(case)
        timeline = wire_contract.timeline(case, data["chars"], instant)
        assert timeline.device and timeline.published
        sent = [op for op in timeline.operations if type(op.kind) is bool or op.kind is None]
        assert all(op.characteristic == WRITE and op.kind is True for op in sent)
        assert [op.payload for op in sent if op.command == "connect"] == [b"\x1b"] * 5 + [
            b"\x1c"
        ] * 5
        assert {op.payload for op in sent}.isdisjoint(
            {b"\0", *(byte for pair in RESTRICTED.values() for byte in pair)}
        )
        assert all(op.characteristic == READ for op in timeline.operations if op.kind == "read")
