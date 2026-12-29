"""ErgoBQ 1.9 setup, native motor controls and live feedback."""

import asyncio
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.ergobq.controller import (
    DEVICE_INFO,
    FAULT_FLAGS,
    FAULTS,
    POSITIONS,
    SIDE,
)
from custom_components.adjustable_bed.codec import ergobq as codec
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import _cover_entities_for
from custom_components.adjustable_bed.number import _number_entities_for
from custom_components.adjustable_bed.pairing import (
    build_pair_entry_data,
    rebuild_pair_entry_data,
    side_setup,
)
from custom_components.adjustable_bed.profiles import ergobq as app
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.test_ergobq import bed, frames
from tests.test_ergobq_native_surface import report


@pytest.mark.parametrize(("product", "axes"), [
    ("txbazdssmqcnndfc", (1, 2, 3, 4)),
    ("txbazdssmqcnndfd", (1, 2, 3)),
    ("txbazdssmqcnndfe", (1, 2, 4)),
    ("txbazdssmqcnndff", (1, 2)),
])
async def test_product_setup_reaches_only_its_native_motor_controls(hass, product, axes):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._discovery_info = Mock(
        spec=BluetoothServiceInfoBleak, address="AA:BB:CC:DD:EE:FF",
        rssi=-60, service_uuids=[codec.SERVICE], manufacturer_data={}, connectable=True,
        device=None, advertisement=None, tx_power=None, time=0, source="local",
        service_data={codec.IDENTITY_SERVICE: product.encode() + b"\x01"},
    )
    flow._discovery_info.name = "BSQ Bed"
    confirm = await flow.async_step_bluetooth_confirm()
    assert confirm["step_id"] == "bluetooth_confirm"
    confirm_schema = confirm["data_schema"]
    assert confirm_schema is not None
    choice = confirm_schema({})
    assert choice == {"bed_type": "ergobq:v1_9"}
    form = await flow.async_step_bluetooth_confirm(choice)
    assert form["step_id"] == "profile_questions"
    schema = form["data_schema"]
    assert schema is not None
    assert flow._manual_data["product_type"] == product
    assert app.SERIAL not in {field.schema for field in schema.schema}
    settings = await flow.async_step_profile_questions(schema({"product_type": product}))
    assert settings["step_id"] == "finish_settings"
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await flow.async_step_finish_settings({"name": "ErgoBQ", "connection_mode": "always"})
    data = finish.call_args.args[0]
    assert data["motor_count"] == len(axes)
    assert data[const.CONF_PROTOCOL_VARIANT] == const.ERGOBQ_VARIANT_1_9

    ctrl, _, client, receive, _ = await bed(entry_data=data, current=True)
    entry = MockConfigEntry(domain=const.DOMAIN, title="ErgoBQ", data=data)
    entry.add_to_hass(hass)
    co = AdjustableBedCoordinator(hass, entry)
    co._client, co._controller, co._link_ready = client, ctrl, True
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    ctrl._coordinator = co
    assert ctrl.axes == axes
    numbers = {e.entity_description.key: e for e in _number_entities_for(hass, co)}
    motor_numbers = {key for key in numbers if key.startswith("controller_number_ergobq_target_")}
    assert motor_numbers == {f"controller_number_ergobq_target_{dp}" for dp in axes}
    assert ctrl.held_control_options == tuple(f"{dp}_{d}" for dp in axes for d in ("up", "down"))

    try:
        report(receive, codec.enumeration(9, 0), *(codec.number(dp, 14) for dp in range(1, 5)))
        for dp, cover in zip(axes, _cover_entities_for(hass, co), strict=True):
            cover.hass = hass
            cover.async_write_ha_state = Mock()
            number = numbers[f"controller_number_ergobq_target_{dp}"]
            number.hass = hass
            number.async_write_ha_state = Mock()
            assert number.native_value == 14
            await cover.async_open_cover()
            await cover.async_open_cover()
            await cover.async_close_cover()
            await number.async_set_native_value(9)
            assert frames(client)[-4:] == [
                codec.publish((codec.number(dp, value),)).hex() for value in (15, 16, 15, 9)
            ]
            assert number.native_value == 14
        assert all(co.controller_state.get(POSITIONS[dp]) is None for dp in set(range(1, 5)) - set(axes))
    finally:
        await co.async_shutdown()


async def test_current_taps_need_feedback_on_the_same_link_and_clamp_at_limits():
    controller, _, client, receive, _ = await bed(current=True)
    with raises_key("ergobq_position_required"):
        await controller.move_head_up()
    assert frames(client) == []

    report(receive, codec.enumeration(9, 0), codec.number(1, 65), codec.number(2, 0))
    await controller.move_head_up()
    await controller.move_legs_down()
    assert frames(client) == ["55aa000400080102000400000041f3c7", "55aa000400080202000400000000d647"]

    controller.on_disconnect()
    await controller.start_notify()
    controller._authorized = True
    report(receive, codec.number(1, 20))
    with raises_key("ergobq_position_required"):
        await controller.move_head_up()


@pytest.mark.parametrize("invalid_position", [-1, 65535])
async def test_invalid_position_supersedes_an_earlier_valid_baseline(invalid_position):
    controller, _, client, receive, state = await bed(current=True)
    report(receive, codec.enumeration(9, 0), codec.number(1, 20))
    report(receive, codec.enumeration(9, 0), codec.number(1, invalid_position))
    with virtual_clock(), raises_key("ergobq_position_required"):
        await controller.move_head_down()
    assert frames(client) == [codec.frame(2).hex()]
    assert state[POSITIONS[1]] is None


@pytest.mark.parametrize(("old_route", "new_route"), [(0, 1), (1, 0)])
async def test_1_9_tap_uses_only_positions_from_the_selected_route(old_route, new_route):
    controller, _, client, receive, state = await bed(current=True)
    report(receive, codec.enumeration(9, old_route), codec.number(1, 40))
    await controller.move_head_up()
    select = next(spec for spec in controller.controller_select_specs if spec.key == "ergobq_side")
    await select.select_fn(controller, ("a", "b")[new_route])
    assert state[POSITIONS[1]] is None

    with virtual_clock():
        pending = asyncio.create_task(controller.move_head_down())
        await asyncio.sleep(0.05)
        report(receive, codec.number(1, 40))
        report(receive, codec.enumeration(9, new_route))
        report(receive, codec.enumeration(9, old_route), codec.number(1, 39))
        report(receive, codec.number(1, 39))
        await asyncio.sleep(0.05)
        assert not pending.done()
        assert len(frames(client)) == 2
        assert state[POSITIONS[1]] is None
        assert state[SIDE] == ("a", "b")[new_route]
        report(receive, codec.enumeration(9, new_route), codec.number(1, 20))
        await pending
        report(receive, codec.enumeration(9, old_route), codec.number(1, 39))
        report(receive, codec.number(1, 39))
        assert state[POSITIONS[1]] == 20
        assert state[SIDE] == ("a", "b")[new_route]
        await controller.move_head_down()

    assert frames(client) == [
        codec.publish((codec.number(1, 41),)).hex(),
        codec.publish((codec.enumeration(9, new_route),)).hex(),
        codec.publish((codec.number(1, 19),)).hex(),
        codec.publish((codec.number(1, 18),)).hex(),
    ]


@pytest.mark.parametrize("actual_route", [0, 1], ids=["write-did-not-land", "write-landed"])
async def test_failed_route_write_refreshes_the_actual_side_before_next_tap(actual_route):
    controller, _, client, receive, state = await bed(current=True)
    report(receive, codec.enumeration(9, 0), codec.number(1, 40))
    route_write = codec.publish((codec.enumeration(9, 1),))
    full_query = codec.frame(2)

    async def write(_characteristic, packet, **_kwargs):
        if packet == route_write:
            raise BleakError("GATT callback failed")
        if packet == full_query:
            report(receive, codec.enumeration(9, 1 - actual_route), codec.number(1, 39))
            assert state[POSITIONS[1]] is None
            asyncio.get_running_loop().call_later(
                0.05, report, receive, codec.enumeration(9, actual_route), codec.boolean(30, False),
                *(codec.number(dp, 20) for dp in controller.axes),
            )

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        with pytest.raises(BleakError, match="GATT callback failed"):
            await controller.publish((codec.enumeration(9, 1),))
        assert state[SIDE] == ("a", "b")[actual_route]
        await controller.move_head_down()
    assert frames(client) == [route_write.hex()] * 3 + [
        full_query.hex(), codec.publish((codec.number(1, 19),)).hex(),
    ]


@pytest.mark.parametrize("acknowledged", [False, True])
async def test_full_refresh_overrides_a_requested_or_confirmed_route(acknowledged):
    controller, _, client, receive, state = await bed(current=True)
    report(receive, codec.enumeration(9, 0), codec.number(1, 15))
    route_write = codec.publish((codec.enumeration(9, 1),))
    full_query = codec.frame(2)

    async def write(_characteristic, packet, **_kwargs):
        if packet == route_write and acknowledged:
            report(receive, codec.enumeration(9, 1), codec.number(1, 15))
        elif packet == full_query:
            report(receive, codec.enumeration(9, 0), codec.boolean(30, False),
                   *(codec.number(dp, 42 if dp == 1 else 20) for dp in controller.axes))

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.publish((codec.enumeration(9, 1),))
        if acknowledged:
            await controller.refresh_state()
        await controller.move_head_down()
    assert state[SIDE] == "a"
    assert state[POSITIONS[1]] == 42
    assert frames(client) == [
        route_write.hex(), full_query.hex(), codec.publish((codec.number(1, 41),)).hex(),
    ]


async def test_tap_retry_never_resends_a_target_superseded_by_feedback():
    controller, _, client, receive, state = await bed(current=True)
    report(receive, codec.enumeration(9, 0), codec.number(1, 41))
    first = codec.publish((codec.number(1, 40),))

    async def write(_characteristic, packet, **_kwargs):
        if packet == first:
            report(receive, codec.enumeration(9, 0), codec.number(1, 11))
            raise BleakError("Write settled with a newer position")

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        with raises_key("ergobq_position_required"):
            await controller.move_head_down()
        assert state[POSITIONS[1]] == 11
        await controller.move_head_down()
    assert frames(client) == [first.hex(), codec.publish((codec.number(1, 10),)).hex()]


async def test_untagged_feedback_after_an_absolute_write_requires_a_side_refresh():
    controller, _, client, receive, _ = await bed(current=True)
    report(receive, codec.enumeration(9, 0), codec.number(1, 40))
    query = codec.frame(2)

    async def write(_characteristic, packet, **_kwargs):
        if packet == query:
            report(receive, codec.enumeration(9, 0), codec.boolean(30, False),
                   *(codec.number(dp, 10) for dp in controller.axes))

    client.write_gatt_char.side_effect = write
    await controller.target(1, 10)
    report(receive, codec.number(1, 40))
    await controller.move_head_down()
    assert frames(client) == [
        codec.publish((codec.number(1, 10),)).hex(), query.hex(),
        codec.publish((codec.number(1, 9),)).hex(),
    ]


@pytest.mark.parametrize("interrupt", ["stop", "cancel", "reconnect"])
async def test_waiting_tap_never_replays_after_an_interruption(interrupt):
    controller, coordinator, client, old_receive, _ = await bed(current=True)
    with virtual_clock():
        pending = asyncio.create_task(controller.move_head_up())
        await asyncio.sleep(0.05)
        assert not pending.done()
        if interrupt == "reconnect":
            controller.on_disconnect()
            coordinator.connection_generation += 1
            await controller.start_notify()
            controller._authorized = True
            receive = client.start_notify.await_args.args[1]
            report(old_receive, codec.number(1, 42))
            report(receive, codec.enumeration(9, 0), codec.number(1, 22))
            with pytest.raises(ConnectionError):
                await pending
            assert frames(client) == []
            await controller.move_head_up()
            assert frames(client) == [codec.publish((codec.number(1, 23),)).hex()]
            return
        if interrupt == "stop":
            coordinator.cancel_command.set()
        else:
            pending.cancel()
        report(old_receive, codec.number(1, 42))
        with pytest.raises(asyncio.CancelledError):
            await pending
    assert frames(client) == []
    if interrupt == "stop":
        await controller.stop_all()
        assert frames(client) == ["55aa000400050501000101813c"]


@pytest.mark.parametrize(("saved_variant", "choice", "staged_variant", "count"), [
    (None, "ergobq:v1_9", "v1_9", 3),
    ("v1_9", "ergobq", "auto", 4),
])
async def test_reconfigure_stages_layout_changes_without_modifying_the_saved_entry(
    hass, saved_variant, choice, staged_variant, count,
):
    data = {
        "address": "AA:BB:CC:DD:EE:FF", "bed_type": "ergobq",
        "product_type": "txbazdssmqcnndfd", app.SERIAL: "000000000400",
    }
    if saved_variant is not None:
        data[const.CONF_PROTOCOL_VARIANT] = saved_variant
    entry = MockConfigEntry(domain=const.DOMAIN, title="ErgoBQ", data=data)
    entry.add_to_hass(hass)
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": "reconfigure", "entry_id": entry.entry_id}
    await flow.async_step_reconfigure()
    form = await flow.async_step_reconfigure_bed_type({"bed_type": choice})
    assert form["step_id"] == "profile_questions"
    assert form["data_schema"] is not None
    answers = {"product_type": data["product_type"]}
    if staged_variant == "auto":
        answers[app.SERIAL] = data[app.SERIAL]
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await flow.async_step_profile_questions(form["data_schema"](answers))
    assert finish.call_args.args[0][const.CONF_PROTOCOL_VARIANT] == staged_variant
    assert finish.call_args.args[0]["motor_count"] == count
    assert dict(entry.data) == data


@pytest.mark.parametrize(("right_product_saved", "product_right"), [
    (False, "txbazdssmqcnndfd"), (True, "txbazdssmqcnndfd"), (True, "txbazdssmqcnndfc"),
])
async def test_pair_reconfigure_questions_resolve_each_receiver_before_comparing_layouts(
    hass, right_product_saved, product_right,
):
    left = {"address": "AA:BB:CC:DD:EE:01", "bed_type": "ergobq", "motor_count": 2,
            "product_type": "txbazdssmqcnndfc", app.STAMP: "test-left"}
    right = {"address": "AA:BB:CC:DD:EE:02", "bed_type": "ergobq", "motor_count": 2,
             app.STAMP: "test-right"}
    if right_product_saved:
        right["product_type"] = product_right
    data = build_pair_entry_data(left, right, name="ErgoBQ")
    entry = MockConfigEntry(domain=const.DOMAIN, title="ErgoBQ", data=data)
    entry.add_to_hass(hass)
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": "reconfigure", "entry_id": entry.entry_id}
    await flow.async_step_reconfigure()
    first = await flow.async_step_reconfigure_bed_type({"bed_type": "ergobq:v1_9"})
    assert first["step_id"] == "profile_questions"
    advertisement = Mock(name="right advertisement", spec=BluetoothServiceInfoBleak)
    advertisement.name = "BSQ right"
    advertisement.service_data = {codec.IDENTITY_SERVICE: product_right.encode()}

    async def finish(staged, _title):
        return await flow._async_continue_pair(staged)

    with (
        patch.object(flow, "_finish_with_verify", side_effect=finish),
        patch("custom_components.adjustable_bed.config_flow.bluetooth.async_last_service_info",
              return_value=advertisement) as history,
    ):
        second = await flow.async_step_profile_questions({
            "product_type": left["product_type"], app.STAMP: "new-left",
        })
        assert second["step_id"] == "profile_questions"
        history.assert_called_once_with(hass, right["address"], connectable=False)
        assert "Right, AA:BB:CC:DD:EE:02" in second["description_placeholders"]["profile"]
        assert flow._manual_data["product_type"] == product_right
        assert flow._manual_data[app.STAMP] == "test-right"
        assert not flow._pair_layouts
        result = await flow.async_step_profile_questions({"product_type": product_right})
    compatible = product_right == left["product_type"]
    right_count = 4 if compatible else 3
    if compatible:
        assert result is None
        rebuilt, options = rebuild_pair_entry_data(data, {}, flow._pair_staged, flow._pair_layouts)
        assert side_setup(rebuilt, const.SIDE_LEFT, options)[app.STAMP] == "new-left"
        assert side_setup(rebuilt, const.SIDE_RIGHT, options)[app.STAMP] == "test-right"
    else:
        assert result["step_id"] == "migration_split"
        assert flow._split_reason[0] == "cannot_combine"
    left_staged, right_staged = (flow._pair_staged[side] for side in const.PAIR_SIDES)
    assert (left_staged[app.STAMP], right_staged[app.STAMP]) == ("new-left", "test-right")
    assert (left_staged["motor_count"], right_staged["motor_count"]) == (4, right_count)
    assert [flow._pair_layouts[side]["motor_count"] for side in const.PAIR_SIDES] == [4, right_count]
    assert dict(entry.data) == data


async def test_corrected_metadata_and_fault_paths_update_and_clear_native_state():
    _, _, _, receive, state = await bed(current=True)
    receive(None, bytearray(codec.frame(1, b"\x01\x01\x04 X \x00\x02\x02H1\x03\x04V2.0")))
    assert tuple(state[key] for key in DEVICE_INFO) == ("X", "H1", "2.0")
    receive(None, bytearray(codec.frame(1, b"\x02\x02H1\x02\x02H2\x03\x05V")))
    assert tuple(state[key] for key in DEVICE_INFO) == (None, "H2", None)

    for wire, expected in (
        (codec.raw(31, bytes.fromhex("0780010203")), 0x80010203),
        (codec.DP(31, codec.Kind.STRING, b" 0X11:80-01 02.03 "), 0x80010203),
        (codec.number(31, -2), 0xFFFFFFFE),
        (codec.DP(31, codec.Kind.STRING, b"0x: ---"), 0),
    ):
        report(receive, wire)
        assert state[FAULTS] == expected
        assert [state[key] for key in FAULT_FLAGS.values()] == [
            bool(expected & (1 << bit)) for bit in range(8)
        ]
    report(receive, codec.number(31, 1))
    report(receive, codec.raw(31, b""))
    assert state[FAULT_FLAGS["head_motor"]] is True
