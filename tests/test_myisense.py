"""Session safety, explicit receiver ownership and local memory on myisense."""

import asyncio
from contextlib import ExitStack
from struct import pack
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.myisense.controller import Base
from custom_components.adjustable_bed.beds.myisense.light import Light
from custom_components.adjustable_bed.beds.myisense.paired import Pair
from custom_components.adjustable_bed.beds.myisense.pump import Pump
from custom_components.adjustable_bed.beds.myisense.session import BASE, Session
from custom_components.adjustable_bed.bluetooth_freshness import FreshnessStatus
from custom_components.adjustable_bed.card import CARD_UTILITY
from custom_components.adjustable_bed.codec import myisense as wire
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow, CapabilityReport
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedCommandTimedOutError, BedNotConnectedError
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
    assert (
        peer.write_command.await_args.kwargs["deadline"]
        == owner.write_command.await_args.kwargs["deadline"]
    )


@pytest.mark.parametrize(("foot", "frame"), [(120, 3), (80, 2)])
async def test_seek_uses_the_latest_foot_reading_after_the_head_moves(foot, frame):
    base = _base()

    def move(command, **kwargs):
        if command.hex() == MYISENSE_FRAMES[1]:
            base.receive(pack("<3xHH8x", 120, foot))
        else:
            base.receive(pack("<3xHH8x", 120, 100))

    base.write_command.side_effect = move
    await base.seek((120, 100))
    assert base.write_command.await_args.args[0].hex() == MYISENSE_FRAMES[frame]


@pytest.mark.parametrize("shared", [False, True])
async def test_seek_rejects_completion_after_the_axis_deadline(monkeypatch, shared):
    base = _base()
    loop = asyncio.get_running_loop()
    now = loop.time()
    monkeypatch.setattr(loop, "time", lambda: now)

    def late_pulse(frame, *args, **kwargs):
        nonlocal now
        if frame.hex() == MYISENSE_FRAMES[3]:
            now += 31
            base.receive(pack("<3xHH8x", 120, 20))

    base.write_command.side_effect = late_pulse
    with pytest.raises(BedCommandTimedOutError):
        await base.seek((120, 20), shared=AsyncMock(side_effect=late_pulse) if shared else None)


async def test_finish_identification_reports_failed_release_without_repeating_flat():
    base = _base("flex")
    owner = base._coordinator
    owner.async_disconnect = AsyncMock(return_value=False)
    with pytest.raises(HomeAssistantError) as err:
        await base.identify(finish=True)
    assert err.value.translation_key == "myisense_disconnect"
    base.write_command.assert_awaited_once()
    guard = owner.async_disconnect.await_args.kwargs["expected_session"]
    assert guard()
    owner.client = Mock(is_connected=True)
    assert not guard()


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


async def test_unconfirmed_light_toggle_allows_a_new_press(monkeypatch):
    base = _base()
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.myisense.controller.LIGHT_CONFIRM_SECONDS", 0
    )
    base._query = AsyncMock()
    with pytest.raises(BedCommandTimedOutError):
        await base.lights_toggle()
    assert not base._light.pending and base._correction is None
    base._query.side_effect = lambda: base.receive(pack("<3xHH7x?", 120, 20, True))
    base.write_command.reset_mock()
    await base.lights_on()
    assert base.write_command.await_count == 2
    assert base.status.light and not base._light.pending


@pytest.mark.parametrize("query_only", [False, True])
async def test_light_correction_arriving_after_the_last_query_is_sent(monkeypatch, query_only):
    base = _base()

    def late_reports():
        for _ in range(6):
            base.receive(pack("<3xHH7x?", 120, 20, False))

    def query(*, deadline=None):
        if base._query.await_count == 5:
            asyncio.get_running_loop().call_soon(late_reports)
        elif base._query.await_count == 6:
            assert deadline is not None and base.write_command.await_count == 3
            base.receive(pack("<3xHH7x?", 120, 20, True))

    def confirm(frame, **kwargs):
        if base.write_command.await_count == 3:
            assert frame == bytes.fromhex(MYISENSE_FRAMES[13])
            if not query_only:
                base.receive(pack("<3xHH7x?", 120, 20, True))

    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.myisense.controller.LIGHT_CONFIRM_SECONDS", 0.1
    )
    base._query = AsyncMock(side_effect=query)
    base.write_command.side_effect = confirm

    async def yield_control(_):
        await asyncio.sleep(0)

    base.pause = yield_control
    await base.lights_on()
    assert base.write_command.await_count == 3
    assert base._query.await_count == (6 if query_only else 5)
    assert base.status.light and not base._light.pending


async def test_light_correction_for_one_report_per_query(monkeypatch):
    base = _base()
    loop = asyncio.get_running_loop()
    start = now = loop.time()
    monkeypatch.setattr(loop, "time", lambda: now)
    toggles, queries = [], []

    async def advance(seconds):
        nonlocal now
        now += max(0, seconds)

    def query(**kwargs):
        queries.append(round(now - start, 3))
        base.receive(pack("<3xHH7x?", 120, 20, len(toggles) == 3))

    def write(frame, **kwargs):
        if frame.hex() == MYISENSE_FRAMES[15]:
            query()
        else:
            assert frame.hex() == MYISENSE_FRAMES[13]
            toggles.append(round(now - start, 3))

    base.pause = advance
    base._query = AsyncMock(side_effect=query)
    base.write_command.side_effect = write
    await base.lights_on()
    assert toggles == [0.1, 0.2, 3]
    assert queries == [0.2, 0.4, 0.6, 0.6, 0.8, 1, 2, 3, 3]
    assert base.status.light and not base._light.pending


@pytest.mark.parametrize("shortcut", [False, True])
@pytest.mark.parametrize("confirmed", [False, True])
async def test_last_massage_attempt_needs_the_same_confirmation_as_earlier_attempts(
    monkeypatch, shortcut, confirmed
):
    base = _base()
    if not confirmed:
        monkeypatch.setattr(
            "custom_components.adjustable_bed.beds.base.LIGHT_REPORT_WAIT_SECONDS", 0
        )
    base.receive(pack("<3xHHBBiB?", 120, 20, 0, 0, 15356416, 0, False))
    base._query = AsyncMock(
        side_effect=lambda **_: base.receive(pack("<3xHHBBiB?", 120, 20, 0, 0, 15356416, 0, False))
    )

    def report():
        timer = 0 if confirmed and base.massage_mode_step.await_count == 10 else 15356416
        data = pack("<3xHHBBiB?", 120, 20, 0, 0, timer, 0, False)
        if timer or shortcut:
            base.receive(data)
        else:
            asyncio.get_running_loop().call_soon(base.receive, data)

    base.massage_mode_step = AsyncMock(side_effect=report)
    action = base.shortcut("massage_off") if shortcut else base.massage_off()
    if confirmed:
        await action
    else:
        with pytest.raises(BedCommandTimedOutError):
            await action
    assert base.massage_mode_step.await_count == 10


async def test_massage_off_queries_after_the_final_step_without_unsolicited_feedback(monkeypatch):
    base = _base()
    monkeypatch.setattr("custom_components.adjustable_bed.beds.base.LIGHT_REPORT_WAIT_SECONDS", 0)
    base.receive(pack("<3xHHBBiB?", 120, 20, 0, 0, 15356416, 0, False))
    base.massage_mode_step = AsyncMock()
    base._query = AsyncMock(side_effect=lambda **_: base.receive(pack("<3xHH8x", 120, 20)))
    await base.massage_off()
    assert base.massage_mode_step.await_count == 10
    base._query.assert_awaited_once()
    assert base.status.seconds == 0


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


def test_pump_favorite_saves_use_the_cards_confirmed_actions():
    pump = Pump(_FactoryCoordinator())
    saves = [spec for spec in pump.controller_button_specs if "_save_" in spec.key]
    assert len(saves) == 6
    assert all(
        spec.card == CARD_UTILITY and spec.requires_confirmation and spec.enforce_confirmation
        for spec in saves
    )


def _idle_pump():
    owner = _FactoryCoordinator()
    owner.record_command_trace = Mock()
    owner.client = Mock(is_connected=True, services=FakeServices(layouts()["myisense_pump"]))
    owner.async_disconnect = AsyncMock()
    pump = owner.controller = Pump(owner)
    pump.bind()
    pump._idle = True
    pump._read_sides = AsyncMock()
    return pump


@pytest.mark.parametrize("stop", [False, True])
async def test_failed_pressure_write_requires_new_status_before_pressure_or_stop(stop):
    pump = _idle_pump()
    pump.client.write_gatt_char = AsyncMock(side_effect=ConnectionError)
    pump.client.read_gatt_char = AsyncMock(return_value=b"\1\0")
    with pytest.raises(ConnectionError):
        await pump.set_pressure("left", 55)
    if stop:
        await pump.stop_all()
    else:
        with pytest.raises(ServiceValidationError):
            await pump.set_pressure("right", 45)
    pump.client.read_gatt_char.assert_awaited_once()
    pump.client.write_gatt_char.assert_awaited_once()


@pytest.mark.parametrize("stop", [False, True])
async def test_pump_deadline_settles_the_backend_before_releasing_the_lane(monkeypatch, stop):
    pump = _idle_pump()
    monkeypatch.setattr("custom_components.adjustable_bed.beds.myisense.pump.WRITE_TIMEOUT", 0)
    pending = asyncio.get_running_loop().create_future()

    async def blocked(*args, **kwargs):
        await pending

    pump.client.write_gatt_char = blocked
    with pytest.raises(TimeoutError):
        await (pump.stop_all() if stop else pump.set_pressure("left", 55))
    assert pending.cancelled()
    pump._coordinator.async_disconnect.assert_not_awaited()


async def test_pump_shortcut_deadline_includes_the_initial_delay():
    pump = _idle_pump()
    pump.pause = AsyncMock()
    pump._write_gatt_with_retry = AsyncMock(side_effect=TimeoutError)
    shortcut = next(
        spec
        for spec in pump.controller_number_specs
        if spec.key == "myisense_left_firmness_shortcut"
    )
    loop = asyncio.get_running_loop()
    start = loop.time()
    with pytest.raises(TimeoutError):
        await shortcut.set_fn(pump, 55.0)
    pump.pause.assert_awaited_once_with(2)
    deadline = pump._write_gatt_with_retry.await_args.kwargs["write_deadline"]
    assert start + 8 <= deadline <= loop.time() + 8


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
@pytest.mark.parametrize(
    "outcome", ["valid", "wrong_roles", "missing", "stale", "device_unresolved"]
)
async def test_explicit_product_probe_never_operates_the_receiver(
    hass, enable_custom_integrations, product, outcome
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
    if outcome == "wrong_roles":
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
        if outcome in FreshnessStatus:
            stack.enter_context(
                patch.object(
                    AdjustableBedConfigFlow,
                    "_probe_capabilities",
                    return_value=CapabilityReport(freshness=FreshnessStatus(outcome)),
                )
            )
        result = await finish_check(hass, await manager.async_configure(flow, {CONF_NAME: "Bed"}))
        if outcome in FreshnessStatus:
            establish.assert_not_awaited()
            hint = "couldn't open" if outcome == "device_unresolved" else "isn't advertising"
            assert hint in result["description_placeholders"]["capabilities"]
        else:
            assert establish.await_args.kwargs["use_services_cache"] is False
        assert result["step_id"] == "verify_connection"
        client.read_gatt_char.assert_not_awaited()
        client.write_gatt_char.assert_not_awaited()
        client.start_notify.assert_not_awaited()
        if outcome == "valid":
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
async def queen_base(
    hass, mock_coordinator_connected, mock_bleak_client, mock_establish_connection
):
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
        await hass.services.async_call(const.DOMAIN, service, {**target, **extra}, blocking=True)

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
        MYISENSE_FRAMES[1],
        MYISENSE_FRAMES[3],
    ]


async def test_coordinator_startup_selects_i5_shortcut_timing(queen_base, mock_bleak_client):
    assert await queen_base.async_connect()
    assert [item.args[0].uuid for item in mock_bleak_client.read_gatt_char.await_args_list] == list(
        DIS
    )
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
