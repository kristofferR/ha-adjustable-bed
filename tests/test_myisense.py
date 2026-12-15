"""Session safety, explicit receiver ownership and local memory on myisense."""

import asyncio
from contextlib import ExitStack
from struct import pack
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.myisense.controller import Base
from custom_components.adjustable_bed.beds.myisense.light import Light
from custom_components.adjustable_bed.beds.myisense.paired import Pair
from custom_components.adjustable_bed.beds.myisense.pump import Pump
from custom_components.adjustable_bed.beds.myisense.session import BASE, Session
from custom_components.adjustable_bed.codec import myisense as wire
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.profiles.keeson import KeesonCommands as K
from custom_components.adjustable_bed.profiles.myisense import DIS
from custom_components.adjustable_bed.services import async_register_services
from scripts.wire_snapshot import FakeServices
from tests.entity_sends import layouts
from tests.keeson_vectors import MYISENSE_FRAMES
from tests.myisense_vectors import STATUS
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_detection import _make_service_info
from tests.test_langjue import register_bed_device
from tests.test_okin_family_flow import ADDRESS, entry_for, finish_check
from tests.test_vibradorm_family_flow import bluetooth_patches
from tests.test_vmatbasic_public import close


def _base(layout="queen", side=None):
    owner = _FactoryCoordinator()
    owner.entry.data["side"] = side
    owner.client = Mock(is_connected=True)
    base = owner.controller = Base(owner, layout)
    base.bind()
    base.receive(pack("<3xHH8x", 120, 20))
    base.pause = AsyncMock()
    base.write_command = AsyncMock()
    return base


def test_shared_hints_leave_the_app_choice_open():
    for name, services, app in (
        ("A-base-i4 X", [], "myisense"),
        ("base-i5", [], "myisense"),
        ("pump", [wire.PUMP_SERVICE], "myisense_pump"),
    ):
        result = detect_bed_type_detailed(_make_service_info(name, service_uuids=services))
        assert app in (result.bed_type, *(result.ambiguous_types or ()))
        if result.bed_type == app:
            assert result.confidence <= 0.3
    advertised = _make_service_info("base-i4")
    advertised.device.name = "other"
    result = detect_bed_type_detailed(advertised)
    assert "myisense" not in (result.bed_type, *(result.ambiguous_types or ()))
    result = detect_bed_type_detailed(_make_service_info("BASE-I5"))
    assert "myisense" not in (result.bed_type, *(result.ambiguous_types or ()))


@pytest.mark.parametrize(
    ("left", "right", "selected", "expected"),
    [
        (None, None, "left", None),
        (None, (300, 80), "left", None),
        ((120, 20), None, "left", (120, 20)),
        ((120, 20), (300, 80), "right", (300, 80)),
        ((120, 20), None, "right", None),
    ],
)
async def test_pending_memory_resolves_only_the_admitted_side(left, right, selected, expected):
    bases = {"left": _base("split", "left"), "right": _base("split", "right")}
    for side, position in (("left", left), ("right", right)):
        base = bases[side]
        base.restore_persisted_app_state({"position": list(position)} if position else {})
        base.seek = AsyncMock()
    base = bases[selected]
    if expected:
        await base.preset_memory(1)
        base.seek.assert_awaited_once_with(expected, shared=None)
    else:
        with pytest.raises(ServiceValidationError):
            await base.preset_memory(1)
        base.seek.assert_not_awaited()
    for other in bases.values():
        other.write_command.assert_not_awaited()


async def test_live_memory_save_and_equality_press():
    base = _base()
    with pytest.raises(ServiceValidationError):
        await base.preset_memory(1)
    base.write_command.assert_not_awaited()
    base._coordinator.save_app_state = Mock()
    await base.program_memory(1)
    assert base.persisted_app_state == {"position": [120, 20]}
    await base.preset_memory(1)
    assert [a.args[0].hex() for a in base.write_command.await_args_list] == [
        MYISENSE_FRAMES[1],
        MYISENSE_FRAMES[3],
    ]


@pytest.mark.parametrize("side", ["left", "right"])
async def test_flex_memory_only_mirrors_feet(side):
    left, right = _base("flex", "left"), _base("flex", "right")
    owner, peer = (left, right) if side == "left" else (right, left)
    owner.restore_persisted_app_state({"position": [120, 20]})
    with pytest.raises(ServiceValidationError):
        await peer.move_feet_up()
    with pytest.raises(ServiceValidationError):
        await owner.preset_memory(1)
    assert not owner.supports_memory_presets
    assert owner.is_memory_slot_programmable(1)
    assert [spec.key for spec in peer.motor_control_specs if spec.combined_only] == ["feet"]

    async def press(base):
        button = next(b for b in base.controller_button_specs if b.key == f"myisense_recall_{side}")
        assert button.combined_only
        await button.press_fn(base)

    with Pair.admit(
        ((b, b._coordinator.cancel_command) for b in (left, right)), pending=False
    ) as pair:
        await asyncio.gather(*(pair.run(lambda b=b: press(b)) for b in (left, right)))
    assert [a.args[0].hex() for a in owner.write_command.await_args_list] == [
        MYISENSE_FRAMES[1],
        MYISENSE_FRAMES[3],
    ]
    assert [a.args[0].hex() for a in peer.write_command.await_args_list] == [MYISENSE_FRAMES[3]]


async def test_old_callback_and_delayed_motion_cannot_cross_disconnect():
    base = _base("flex")
    client = base.client
    char = client.services.get_service.return_value.get_characteristic.return_value
    char.properties = ("notify", "write")
    client.start_notify = AsyncMock()
    await base.start_notify()
    callback = client.start_notify.await_args.args[1]
    base.write_command.assert_not_awaited()
    base.on_disconnect()
    callback(char, bytearray.fromhex(STATUS[0][0]))
    assert base.status is None
    with pytest.raises(BedNotConnectedError):
        await Session.pause(base, 0)
    assert all(
        b.enforce_confirmation
        for b in base.controller_button_specs
        if b.key in ("myisense_save", "myisense_identify", "myisense_finish")
    )


async def test_idle_remote_light_changes_never_send_corrections():
    base = _base()
    for on in (True, False):
        for _ in range(10):
            base.receive(pack("<3xHH7x?", 120, 20, on))
            await base.async_refresh_diagnostics()
        assert base.status.light is on
        assert base._light.expected is on
    base.write_command.assert_not_awaited()


async def test_latched_secondary_does_not_replace_feedback():
    base = _base()
    previous = base.status
    base.receive(bytes.fromhex(STATUS[1][0]))
    assert base.status is previous
    await base.lights_toggle()
    base.write_command.assert_awaited_once_with(bytes.fromhex(MYISENSE_FRAMES[13]))
    light = Light(expected=False, desired=True, pending=True)
    light.prime()
    assert light.observe(False) == 0
    assert [light.observe(False) for _ in range(5)] == [None] * 4 + [K.TOGGLE_SAFETY_LIGHTS]


async def test_pump_requires_idle_after_started_and_never_stops_while_busy():
    owner = _FactoryCoordinator()
    owner.client = Mock(is_connected=True)
    pump = owner.controller = Pump(owner)
    pump.bind()
    pump._write_gatt_with_retry = AsyncMock()
    pump.role = Mock()
    pump._read_sides = AsyncMock()
    owner.client.read_gatt_char = AsyncMock(side_effect=[b"\0\0", b"\xff\0", b"\0\0"])
    pump._sent_at = asyncio.get_running_loop().time()
    await pump._poll()
    await pump.stop_all()
    await pump.async_prepare_disconnect(owner.client)
    pump._write_gatt_with_retry.assert_not_awaited()
    await pump._poll()
    assert pump._sent_at is not None
    await pump._poll()
    assert pump._sent_at is None
    await pump.async_prepare_disconnect(owner.client)
    assert pump._write_gatt_with_retry.await_args.args == (wire.PUMP_STOP, b"\xff")


@pytest.mark.parametrize("product", ["myisense", "myisense_pump"])
@pytest.mark.parametrize("valid", [False, True])
async def test_explicit_product_probe_never_operates_the_receiver(
    hass, enable_custom_integrations, product, valid
):
    client = SimpleNamespace(
        address=ADDRESS,
        is_connected=True,
        services=FakeServices(layouts()[product]),
        read_gatt_char=AsyncMock(),
        write_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        disconnect=AsyncMock(side_effect=lambda: setattr(client, "is_connected", False)),
    )
    if not valid:
        role = BASE.notify_uuid if product == "myisense" else wire.PUMP_STATUS
        client.services.get_characteristic(role).properties.clear()
    manager = hass.config_entries.flow
    label = "adjustable base" if product == "myisense" else "mattress pump"
    with ExitStack() as stack:
        establish = bluetooth_patches(stack, client)
        result = await manager.async_init(const.DOMAIN, context={"source": "user"})
        flow = result["flow_id"]
        await manager.async_configure(flow, {CONF_ADDRESS: "select_by_app"})
        await manager.async_configure(flow, {const.CONF_BED_TYPE: f"myisense app ({label})"})
        result = await manager.async_configure(flow, {CONF_ADDRESS: ADDRESS})
        if product == "myisense":
            assert result["step_id"] == "profile_questions"
            result = await manager.async_configure(flow, {const.CONF_PROTOCOL_VARIANT: "queen"})
        assert result["step_id"] == "finish_settings"
        result = await finish_check(hass, await manager.async_configure(flow, {CONF_NAME: "Bed"}))
        assert establish.await_args.kwargs["use_services_cache"] is False
        assert result["step_id"] == "verify_connection"
        client.read_gatt_char.assert_not_awaited()
        client.write_gatt_char.assert_not_awaited()
        client.start_notify.assert_not_awaited()
        if valid:
            saved = await manager.async_configure(flow, {})
            assert saved["type"] == FlowResultType.CREATE_ENTRY
            assert saved["data"][const.CONF_BED_TYPE] == product
        else:
            assert set(result["data_schema"].schema["action"].config["options"]) == {
                "retry",
                "change_app",
            }
            manager.async_abort(flow)


@pytest.fixture
async def queen_base(hass, mock_coordinator_connected, mock_bleak_client, mock_establish_connection):
    entry = entry_for(
        hass,
        {
            const.CONF_BED_TYPE: "myisense",
            const.CONF_PROTOCOL_VARIANT: "queen",
            const.CONF_DISABLE_ANGLE_SENSING: True,
            const.CONF_CONNECTION_MODE: "always",
        },
    )
    owner = AdjustableBedCoordinator(hass, entry)
    owner._max_retries = 1
    mock_bleak_client.services = FakeServices(layouts()["myisense"])
    mock_bleak_client.read_gatt_char.side_effect = lambda char: (
        b"base.i5" if char.uuid == DIS[0] else b""
    )
    try:
        yield owner
    finally:
        await owner.async_shutdown()


async def test_registered_memory_actions_require_confirmation_and_a_saved_slot(hass, queen_base):
    device_id = register_bed_device(hass, queen_base, ADDRESS)
    await async_register_services(hass)
    assert await queen_base.async_connect()
    base = queen_base.controller
    base.pause = AsyncMock()
    base.write_command = AsyncMock()
    base.receive(pack("<3xHH8x", 120, 20))
    target = {"device_id": device_id, "preset": 1}

    async def call_service(service, **extra):
        await hass.services.async_call(
            const.DOMAIN, service, {**target, **extra}, blocking=True
        )

    with pytest.raises(ServiceValidationError):
        await call_service("goto_preset")
    with pytest.raises(ServiceValidationError) as error:
        await call_service("save_preset")
    assert error.value.translation_key == "button_confirmation_required"
    with pytest.raises(ServiceValidationError):
        await call_service("save_preset", confirmed=True, preset=2)
    assert not base.persisted_app_state
    await call_service("save_preset", confirmed=True)
    assert base.persisted_app_state == {"position": [120, 20]}
    base.write_command.assert_not_awaited()
    await call_service("goto_preset")
    assert [a.args[0].hex() for a in base.write_command.await_args_list] == [
        MYISENSE_FRAMES[1], MYISENSE_FRAMES[3],
    ]


async def test_coordinator_startup_selects_i5_shortcut_timing(queen_base, mock_bleak_client):
    assert await queen_base.async_connect()
    assert [
        item.args[0].uuid for item in mock_bleak_client.read_gatt_char.await_args_list
    ] == list(DIS)
    base = queen_base.controller
    assert base.model == "base.i5"
    base.pause = AsyncMock()
    base._query = AsyncMock(side_effect=lambda: base.receive(pack("<3xHH8x", 120, 20)))
    await base.shortcut("light_off")
    base.pause.assert_awaited_with(0.2)


@pytest.mark.parametrize("links", ["cold", "reconnected", "starting", "idle_startup", "warm"])
async def test_flex_recall_timing_after_linked_readiness(hass, links):
    children = {}
    for side, address in (("left", "AA:BB:CC:DD:EE:01"), ("right", "AA:BB:CC:DD:EE:02")):
        entry = MockConfigEntry(
            domain=const.DOMAIN,
            data={
                CONF_ADDRESS: address,
                CONF_NAME: "Bed",
                const.CONF_SIDE: side,
                const.CONF_BED_TYPE: "myisense",
                const.CONF_PROTOCOL_VARIANT: "flex",
                const.CONF_DISABLE_ANGLE_SENSING: True,
                const.CONF_CONNECTION_MODE: "idle",
            },
        )
        entry.add_to_hass(hass)
        child = children[side] = AdjustableBedCoordinator(hass, entry)
        child._client = Mock(is_connected=False)
        base = child._controller = Base(child, "flex")
        base.pause = AsyncMock()
        base.write_command = AsyncMock()

        async def connect(*, reset_timer, base=base, child=child):
            base.client.is_connected = True
            child._position_connection_generation += 1
            base.bind()
            base.receive(pack("<3xHH8x", 120, 20))
            child._link_ready = True
            return True

        child._async_connect_locked = AsyncMock(side_effect=connect)
        if links != "cold":
            await connect(reset_timer=False)
    left, right = (c.controller for c in children.values())
    if links in ("reconnected", "starting", "idle_startup"):
        peer = children["right"]
        # Idle mode drops the connecting flag before controller startup finishes.
        peer._connecting = links == "starting"
        peer._link_ready = links == "reconnected"

        async def finish_startup():
            if links == "reconnected":
                peer._position_connection_generation += 1
                peer._client = Mock(is_connected=True)
                right.bind()
            peer._connecting = False
            peer._link_ready = True

        right.async_validate_linked_readiness = finish_startup
    right._feedback = AsyncMock(wraps=right._feedback)
    left.restore_persisted_app_state({"position": [120, 20]})
    parent = MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "linked-app"})
    parent.add_to_hass(hass)
    pair = PairedBedCoordinator(
        hass, parent, children, connection_mode=const.PAIR_CONNECTION_MODE_CONCURRENT
    )
    try:
        await pair.async_execute_controller_command(
            lambda ctrl: ctrl.recall(snoring=False, side="left")
        )
        assert left.pause.await_args_list == [call(1)] * (2 if links == "warm" else 3)
        assert right._feedback.await_count == int(links != "warm")
        assert left.write_command.await_count == 2
        assert right.write_command.await_args_list == [left.write_command.await_args]
        assert left.linked_operation is right.linked_operation is None
    finally:
        for child in children.values():
            await close(child)


@pytest.mark.parametrize("disconnect", [False, True])
async def test_flex_seek_stops_before_head_when_other_side_cancels(disconnect):
    owner, peer = _base("flex", "left"), _base("flex", "right")
    owner.restore_persisted_app_state({"position": [120, 20]})

    def interrupt(_):
        if disconnect:
            peer.on_disconnect()
        else:
            peer._coordinator.cancel_command.set()

    owner.pause.side_effect = interrupt
    with Pair.admit(
        ((b, b._coordinator.cancel_command) for b in (owner, peer)), pending=False
    ) as pair:
        with pytest.raises(asyncio.CancelledError):
            await pair.run(lambda: owner.recall(snoring=False, side="left"))
        assert owner._coordinator.cancel_command.is_set()
    owner.write_command.assert_not_awaited()
    peer.write_command.assert_not_awaited()


@pytest.mark.parametrize("reading", [b"\x00\x01", b"\xff\x00", b"\x00"])
async def test_pump_requires_current_idle_before_pressure_or_stop(reading):
    owner = _FactoryCoordinator()
    owner.client = Mock(is_connected=True, services=FakeServices(layouts()["myisense_pump"]))
    owner.client.read_gatt_char = AsyncMock(return_value=reading)
    pump = owner.controller = Pump(owner)
    pump._read_sides = AsyncMock()
    pump._write_gatt_with_retry = AsyncMock()
    await pump.async_on_connect(Mock())
    with pytest.raises(ServiceValidationError):
        await pump.set_pressure("left", 55)
    await pump.stop_all()
    await pump.async_prepare_disconnect(owner.client)
    pump._write_gatt_with_retry.assert_not_awaited()
    owner.client.read_gatt_char.return_value = b"\0\0"
    await pump._poll()
    await pump.set_pressure("left", 55)
    assert pump._write_gatt_with_retry.await_args.args == (wire.WRITE["left"], b"7")


async def test_cold_combined_light_waits_for_both_connections():
    bases = [_base("split", side) for side in ("left", "right")]
    for base in bases:
        base._light.secondary = True
        base.after_connect = AsyncMock()
    with Pair.admit(((b, b._coordinator.cancel_command) for b in bases), pending=True) as pair:
        await asyncio.gather(*(pair.run(b.lights_toggle) for b in bases))
    for base in bases:
        base.after_connect.assert_awaited_once_with(1.5)
        base.write_command.assert_awaited_once_with(bytes.fromhex(MYISENSE_FRAMES[13]))


@pytest.mark.parametrize("stop", [False, True])
@pytest.mark.parametrize("idle", [False, True])
async def test_pump_rechecks_preempted_status_before_command(stop, idle):
    owner = _FactoryCoordinator()
    owner.client = Mock(is_connected=True, services=FakeServices(layouts()["myisense_pump"]))
    owner.async_disconnect = AsyncMock()
    owner.client.read_gatt_char = AsyncMock(
        side_effect=[b"\0\0", asyncio.CancelledError(), b"\0\0" if idle else b"\1\0"]
    )
    pump = owner.controller = Pump(owner)
    pump._read_sides = AsyncMock()
    pump._write_gatt_with_retry = AsyncMock()
    await pump.async_on_connect(Mock())
    with pytest.raises(asyncio.CancelledError):
        await pump._poll()
    if stop:
        await pump.stop_all()
    elif idle:
        await pump.set_pressure("left", 55)
    else:
        with pytest.raises(ServiceValidationError):
            await pump.set_pressure("left", 55)
    assert owner.client.read_gatt_char.await_count == 3
    if idle:
        assert pump._write_gatt_with_retry.await_args.args == (
            (wire.PUMP_STOP, b"\1") if stop else (wire.WRITE["left"], b"7")
        )
    else:
        pump._write_gatt_with_retry.assert_not_awaited()
