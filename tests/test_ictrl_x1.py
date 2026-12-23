"""iCtrl apps through setup, control, persistence and link changes."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak import BleakError
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.app_profiles import per_side_profile
from custom_components.adjustable_bed.beds.ictrl_x1 import PENDING, ICtrlX1Controller
from custom_components.adjustable_bed.command_scheduler import (
    CommandIntent,
    CommandKind,
    DeviceCommandScheduler,
    HoldClaim,
    HoldLease,
)
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.detection import (
    BED_TYPE_DISPLAY_NAMES,
    detect_bed_type_detailed,
)
from custom_components.adjustable_bed.errors import BedNotConnectedError
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices
from tests.entity_sends import entity_sends
from tests.form_helpers import finish_new_bed, select_options
from tests.hold_lease_wire import virtual_clock
from tests.ictrl_x1_vectors import (
    B1_MEMORIES,
    DIRECTIONS,
    K1_MEMORIES,
    LAYOUTS,
    MEMORIES,
    QUERY,
    STOP,
)
from tests.test_detection import _make_service_info


@pytest.mark.parametrize("name,match", [
    ("iCtrl-", True), ("X-iCtrl-123", True), ("ictrl-123", False), ("iCtrl", False),
])
def test_scan(name, match):
    info = _make_service_info(name=name)
    result = detect_bed_type_detailed(info)
    assert (result.bed_type == "ictrl_x1") is match
    if match:
        assert result.confidence < 0.7
    info.device.name = None
    assert detect_bed_type_detailed(info).bed_type != "ictrl_x1"


@pytest.fixture
async def saved_setup(hass, app):
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    flow.context = {}
    flow._finish_with_verify = AsyncMock()
    await flow.async_step_select_app()
    choice = BED_TYPE_DISPLAY_NAMES[app]
    await flow.async_step_select_app({"bed_type": choice})
    result = await flow.async_step_manual_entry({"address": "AA:BB:CC:DD:EE:FF"})
    await finish_new_bed(flow, result)
    saved = flow._finish_with_verify.await_args.args[0]
    assert saved["bed_type"] == app
    assert saved["has_massage"] is False
    assert saved["motor_pulse_delay_ms"] == 50
    assert not per_side_profile(app, "auto").keys
    return saved


@pytest.mark.parametrize("app", ["ictrl_x1"])
def test_manual_app_setup(saved_setup):
    assert saved_setup["motor_count"] == 3


@pytest.mark.parametrize("name,apps", [
    ("seat-iCtrl-1", {"ictrl_x1", "ictrl_k1", "ictrl_b1"}),
    ("bediCtrl123", {"ictrl_b1"}),
])
async def test_discovery_asks_for_the_app(hass, enable_custom_integrations, name, apps):
    info = _make_service_info(name=name)
    info.connectable = True
    info.service_data = {}
    result = await hass.config_entries.flow.async_init(
        const.DOMAIN, context={"source": "bluetooth"}, data=info,
    )
    assert result["step_id"] == "bluetooth_disambiguate"
    assert select_options(result, "bed_type_choice").keys() == apps | {"show_all"}
    hass.config_entries.flow.async_abort(result["flow_id"])
    for device_name in (None, name.lower()):
        info.device.name = device_name
        detected = detect_bed_type_detailed(info)
        assert apps.isdisjoint([detected.bed_type, *(detected.ambiguous_types or ())])


@pytest.mark.parametrize("app", ["ictrl_k1", "ictrl_b1"])
@pytest.mark.parametrize("number", LAYOUTS)
def test_setup_to_entity_and_action(saved_setup, app, number):
    setup, _ = case(f"{app}:{number}" if number else app)
    assert setup.entry_data.items() <= saved_setup.items()
    b1 = app == "ictrl_b1"
    memories = B1_MEMORIES if b1 else K1_MEMORIES if number < 10 else {}
    drive = asyncio.run(entity_sends(replace(
        setup, entry_data=saved_setup, restored_state={str(n): v[0] for n, v in memories.items()},
    )))
    assert not drive.failures
    ctrl = drive.controller
    assert ctrl.protocol_diagnostics["layout"] == number
    _, axes, home = LAYOUTS[number]
    assert tuple(m.key for m in ctrl.motor_control_specs) == (("motion",) if b1 else ("main", *axes[1:]))
    assert not ctrl.position_number_specs and not ctrl.supports_preset_flat
    assert ctrl.memory_slot_count == len(memories)

    def frames(source):
        return [s.payload.hex() for s in drive.sends if s.source == source]

    release = [STOP] * 5
    assert frames("connect") == [QUERY]
    assert frames("button:stop:press") == release
    assert frames("button:ictrl_snapshot:press") == ([] if b1 else [*release, QUERY])
    held = not b1 and number >= 10
    assert ("home" in ctrl.held_control_options) is held
    expected = [home, *release] if held else [home] if home else []
    assert frames("button:ictrl_home:press") == expected
    assert frames("action:hold_control=home:1000ms") == (expected if held else [])
    for n, (_, recall) in memories.items():
        assert frames(f"button:preset_memory_{n}:press") == [recall]
        assert frames(f"button:program_memory_{n}:press") == [*release, QUERY]
        if b1:
            assert frames(f"button:ictrl_clear_memory_{n}:press") == [*release, QUERY]


async def connect(hass, *entry, app="ictrl_x1", address="11:22:33:44:55:66", route=None, backend=None):
    client = MagicMock(
        is_connected=True, services=FakeServices(case(route or app)[1]), _backend=backend,
        write_gatt_char=AsyncMock(), stop_notify=AsyncMock(),
    )
    runtime = MagicMock(
        client=client, hass=hass, address=address, cancel_command=asyncio.Event(),
        motor_pulse_count=2, async_write_app_state=AsyncMock(),
    )
    ctrl = ICtrlX1Controller(runtime, app=app)

    async def answer_at_once(_char, data, *, response):
        """The receiver can answer before the write itself is confirmed."""
        assert data.hex() == QUERY
        for value in entry:
            notify(runtime, value)

    client.start_notify = AsyncMock()
    client.write_gatt_char.side_effect = answer_at_once
    await ctrl.async_on_connect(SimpleNamespace(client=client, async_start_notify=ctrl.start_notify))
    client.write_gatt_char.side_effect = None
    return ctrl, runtime


@pytest.mark.parametrize("app", ["ictrl_x1", "ictrl_k1", "ictrl_b1"])
async def test_a_report_before_the_question_does_not_pick_the_layout(hass, app):
    """A Stop's late completion can arrive while notifications are switched on."""
    ctrl, runtime = await connect(hass, LAYOUTS[4][0], app=app)
    client = runtime.client

    async def subscribe(char, receive):
        receive(char, bytearray.fromhex(LAYOUTS[0][0]))

    client.start_notify = AsyncMock(side_effect=subscribe)
    fresh = ICtrlX1Controller(runtime, app=app)
    session = SimpleNamespace(client=client, async_start_notify=fresh.start_notify)
    with virtual_clock(), pytest.raises(BedNotConnectedError):
        await fresh.async_on_connect(session)
    assert fresh.protocol_diagnostics["layout"] == 4  # Still the one from before.


def written(runtime):
    return [args.args[1].hex() for args in runtime.client.write_gatt_char.call_args_list]


def notify(runtime, value):
    char, receive = runtime.client.start_notify.call_args.args
    receive(char, bytearray.fromhex(value))


@pytest.mark.parametrize("number", LAYOUTS)
async def test_layout_gates_and_entry_only_selection(hass, number):
    rx, motors, home = LAYOUTS[number]
    ctrl, runtime = await connect(hass, "", "ff", "000e", rx, "0001")
    notify(runtime, LAYOUTS[4][0])  # A monitor reply must never switch the layout.
    assert ctrl.protocol_diagnostics["layout"] == number
    assert tuple(spec.key for spec in ctrl.motor_control_specs) == motors
    assert set(ctrl.held_control_options) == {k for k in DIRECTIONS if k.split("_")[0] in motors}
    assert ctrl.memory_slot_count == (4 if number < 10 else 0)
    assert not ctrl.supports_preset_flat
    assert not ctrl.position_number_specs
    buttons = {spec.key: spec for spec in ctrl.controller_button_specs}
    assert ("ictrl_home" in buttons) is bool(home)
    assert buttons["ictrl_snapshot"].diagnostic
    if home:
        await buttons["ictrl_home"].press_fn(ctrl)
        assert written(runtime) == [QUERY, home]
        published = runtime.handle_controller_state_updates
        published.assert_called_with(PENDING(True))
        notify(runtime, "ff0501aafaeea8")
        published.assert_called_with(PENDING(True))
        notify(runtime, "00" * 12 + "ff0501aafaeea8")
        published.assert_called_with(PENDING(False))
    if number >= 10:
        with pytest.raises(NotImplementedError):
            await ctrl.program_memory_confirmed(1)


async def test_reselect_and_manual_disconnect(hass):
    ctrl, runtime = await connect(hass, LAYOUTS[30][0])
    ctrl.on_connection_release("intentional")
    with virtual_clock():
        await ctrl.stop_notify()
    assert written(runtime) == [QUERY, *([STOP] * 5)]
    runtime.client.stop_notify.assert_awaited_once_with(runtime.client.start_notify.call_args.args[0])
    replacement, other = await connect(hass, "0001")
    assert replacement.protocol_diagnostics["layout"] == 30
    replacement.on_connection_release("idle_timeout")
    await replacement.stop_notify()
    assert written(other) == [QUERY]
    fresh, _ = await connect(hass, "0001", address="22:33:44:55:66:77")
    assert fresh.protocol_diagnostics["layout"] == 0


async def registered_buttons(hass, controller):
    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.button import async_setup_entry
    from custom_components.adjustable_bed.entity_sweep import async_sweep_after_setup
    from tests.test_controller_custom_entities import runtime_for

    runtime = runtime_for(hass, controller)
    hass.data.setdefault(const.DOMAIN, {})[runtime.entry.entry_id] = runtime
    registry = er.async_get(hass)
    rows = {}

    def add(buttons):
        for button in buttons:
            button.entity_id = registry.async_get_or_create(
                "button", const.DOMAIN, button.unique_id, config_entry=runtime.entry,
            ).entity_id
            rows[button.unique_id] = button

    await async_setup_entry(hass, runtime.entry, add)
    async_sweep_after_setup(hass, runtime.entry, ("button",))
    return runtime, registry, rows, runtime.register_controller_state_callback.call_args.args[0]


async def test_reconnect_updates_loaded_buttons(hass):
    fallback, _ = await connect(hass, "0001")
    runtime, registry, rows, discover = await registered_buttons(hass, fallback)
    assert not any(key.endswith("ictrl_home") for key in rows)
    memories = [entity.entity_id for key, entity in rows.items() if "memory_" in key]
    assert len(memories) == 8
    for number in (4, 40):
        live, _ = await connect(hass, LAYOUTS[number][0])
        runtime.controller = runtime.capability_controller = live
        discover({})
        await hass.async_block_till_done()
        assert any(key.endswith("ictrl_home") for key in rows)
        assert all((registry.async_get(row) is not None) == (number == 4) for row in memories)


@pytest.mark.parametrize("during_write", [False, True])
async def test_disconnect_invalidates_unconfirmed_target(hass, during_write):
    ctrl, runtime = await connect(hass, LAYOUTS[4][0])
    if during_write:
        runtime.client.write_gatt_char.side_effect = lambda *_a, **_kw: ctrl.on_disconnect()
    await ctrl.home()
    if not during_write:
        runtime.handle_controller_state_updates.assert_called_with(PENDING(True))
        ctrl.on_disconnect()
    notify(runtime, "ff0501aafaffa4")
    runtime.handle_controller_state_updates.assert_called_with(PENDING(None))


@pytest.mark.parametrize("app,number", [
    *((app, n) for app in ("ictrl_x1", "ictrl_k1") for n in range(5)),
    *(("ictrl_b1", n) for n in LAYOUTS),
])
async def test_local_memories_save_and_reopen_on_every_supported_layout(hass, app, number):
    ctrl, runtime = await connect(hass, LAYOUTS[number][0], app=app)
    memories = {"ictrl_x1": MEMORIES, "ictrl_k1": K1_MEMORIES, "ictrl_b1": B1_MEMORIES}[app]
    native = runtime.client.write_gatt_char
    with virtual_clock():
        for slot, (position, _) in memories.items():
            async def answer(_char, data, *, response, raw=position):
                if data.hex() == QUERY:
                    notify(runtime, "ff0501aafaffa4")
                    notify(runtime, "000e00" + raw)

            native.side_effect = answer
            native.reset_mock()
            await ctrl.preset_memory(slot)
            assert written(runtime) == [QUERY]
            assert str(slot) not in ctrl.persisted_app_state
            with pytest.raises(ServiceValidationError):
                await ctrl.program_memory(slot)
            button = next(s for s in ctrl.controller_button_specs if s.key == f"program_memory_{slot}")
            assert button.requires_confirmation and button.enforce_confirmation and not button.hold
            await button.confirmed_press_fn(ctrl)
            assert written(runtime) == [QUERY, *([STOP] * 5), QUERY]
            assert ctrl.persisted_app_state[str(slot)] == position
    stored = runtime.async_write_app_state.await_args.args[1]
    assert stored == ctrl.persisted_app_state
    reopened, other = await connect(hass, LAYOUTS[number][0], app=app)
    reopened.restore_persisted_app_state({})
    reopened.restore_persisted_app_state(stored)
    for slot in memories:
        await reopened.preset_memory(slot)
    assert written(other) == [QUERY, *(recall for _, recall in memories.values())]


async def test_failed_save_never_replaces_a_memory(hass):
    ctrl, runtime = await connect(hass, LAYOUTS[4][0])
    existing = {"1": MEMORIES[1][0]}
    ctrl.restore_persisted_app_state(existing)
    with virtual_clock(), pytest.raises(HomeAssistantError):
        await ctrl.program_memory_confirmed(1)
    notify(runtime, LAYOUTS[2][0])
    assert ctrl.persisted_app_state == existing
    runtime.async_write_app_state.assert_not_awaited()
    assert ctrl.requires_connection_reset


@pytest.mark.parametrize("fault", ["write_error", "cancel_after_commit"])
async def test_save_keeps_live_and_durable_positions_together(hass, hass_storage, fault):
    from homeassistant.helpers import storage
    from homeassistant.util.file import WriteError
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
    from custom_components.adjustable_bed.profiles.ictrl_x1 import LAYOUTS as APP_LAYOUTS
    from tests.app_state_helpers import restart_app_state, stored_app_state, write_app_state

    entry = MockConfigEntry(
        domain=const.DOMAIN, data={"address": "11:22:33:44:55:66", "bed_type": "ictrl_x1"},
    )
    entry.add_to_hass(hass)
    runtime = AdjustableBedCoordinator(hass, entry)
    ctrl = runtime._controller = ICtrlX1Controller(runtime)
    ctrl.session.layout = APP_LAYOUTS[4]
    await write_app_state(runtime, {"1": MEMORIES[1][0]})
    await runtime._async_restore_app_state(ctrl)
    write = runtime.async_write_app_state

    async def persist(controller, state):
        await write(controller, state)
        # Completion arrives after the file was written, before the new slot is visible.
        runtime.handle_controller_state_updates(PENDING(False))
        task.cancel()
        await asyncio.sleep(0)

    with patch.object(ctrl, "_snapshot", return_value=bytes.fromhex(MEMORIES[4][0])):
        if fault == "write_error":
            with (
                patch.object(storage._FileStoreIO, "async_write", side_effect=WriteError("disk full")),
                pytest.raises(HomeAssistantError) as error,
            ):
                await ctrl.program_memory_confirmed(1)
            assert error.value.translation_key == "ictrl_save_failed"
            expected = {"1": MEMORIES[1][0]}
        else:
            with patch.object(runtime, "async_write_app_state", persist), pytest.raises(asyncio.CancelledError):
                task = asyncio.create_task(ctrl.program_memory_confirmed(1))
                await task
            expected = {"1": MEMORIES[4][0]}
    assert ctrl.persisted_app_state == await stored_app_state(runtime) == expected
    await restart_app_state(hass, runtime.address)
    assert await stored_app_state(AdjustableBedCoordinator(hass, entry)) == expected


async def test_timed_hold_settles_in_flight_write_before_release(hass):
    ctrl, runtime = await connect(hass, LAYOUTS[1][0])
    events = []

    async def delayed(_char, data, *, response):
        if data.hex() != STOP:
            await asyncio.sleep(0.080)
        events.append((round(clock.now * 1000), data.hex()))

    runtime.client.write_gatt_char.side_effect = delayed
    with virtual_clock() as clock:
        await ctrl.hold_control("back_up", 50)
    assert events == [(80, DIRECTIONS["back_up"]), *((80 + i * 50, STOP) for i in range(5))]


@pytest.mark.parametrize("interrupt", ["cancel", "write", "replace"])
async def test_release_settles_only_on_starting_link(hass, interrupt):
    ctrl, runtime = await connect(hass, LAYOUTS[1][0])
    first = runtime.client

    async def interrupt_write(_char, data, *, response):
        if data.hex() != STOP:
            runtime.cancel_command.set()
            if interrupt == "cancel":
                raise asyncio.CancelledError
            if interrupt == "replace":
                runtime.client = MagicMock(write_gatt_char=AsyncMock())
            else:
                raise BleakError("write failed")

    first.write_gatt_char.side_effect = interrupt_write
    error = {"cancel": asyncio.CancelledError, "replace": BedNotConnectedError, "write": BleakError}
    with virtual_clock(), pytest.raises(error[interrupt]):
        await ctrl.move_back_up()
    if interrupt == "replace":
        runtime.client.write_gatt_char.assert_not_awaited()
    else:
        assert written(runtime) == [QUERY, DIRECTIONS["back_up"], *([STOP] * 5)]


@pytest.mark.parametrize("app", ["ictrl_k1", "ictrl_b1"])
async def test_only_b1_failed_entry_write_stops(hass, app):
    ctrl, runtime = await connect(hass, LAYOUTS[4][0], app=app)
    client = runtime.client

    async def reject(_char, data, *, response):
        if data.hex() == QUERY:
            raise BleakError("query failed")

    client.write_gatt_char.side_effect = reject
    client.write_gatt_char.reset_mock()
    with virtual_clock(), pytest.raises(BleakError):
        await ctrl.preset_memory(1)
    assert written(runtime) == [QUERY]
    client.write_gatt_char.reset_mock()
    session = SimpleNamespace(client=client, async_start_notify=AsyncMock())
    with virtual_clock(), pytest.raises(BleakError):
        await ICtrlX1Controller(runtime, app=app).async_on_connect(session)
    assert written(runtime) == [QUERY] + ([STOP] * 5 if app == "ictrl_b1" else [])
    session.async_start_notify.assert_awaited_once_with()


async def test_b1_empty_marker_and_confirmed_reset(hass):
    ctrl, runtime = await connect(hass, "ff0e001234ff0056", app="ictrl_b1")
    assert ctrl.protocol_diagnostics["layout"] == 2  # Empty final token in Main only.
    ctrl.restore_persisted_app_state({"1": "FFFFFFFFFFFF", "2": "ffffffffffff"})
    assert ctrl.persisted_app_state == {"2": "ffffffffffff"}
    await ctrl.preset_memory(2)
    assert written(runtime) == [QUERY, LAYOUTS[40][2]]
    clear = next(s for s in ctrl.controller_button_specs if s.key == "ictrl_clear_memory_2")
    assert clear.requires_confirmation and clear.enforce_confirmation and not clear.hold
    with pytest.raises(ServiceValidationError):
        await clear.press_fn(ctrl)
    runtime.async_write_app_state.assert_not_awaited()

    def answer(_char, data, *, response):
        if data.hex() == QUERY:
            notify(runtime, "ff0e001234ff0056")
            assert not ctrl._capture.done()
            notify(runtime, "ff0e00ffffffffffff")

    runtime.client.write_gatt_char.side_effect = answer
    with virtual_clock():
        await clear.confirmed_press_fn(ctrl)
        assert not ctrl.persisted_app_state
        runtime.async_write_app_state.assert_awaited_once_with(ctrl, {})
        await ctrl.preset_memory(2)
        assert written(runtime)[-7:] == [*([STOP] * 5), QUERY, QUERY]
        await ctrl.program_memory_confirmed(2)
    assert ctrl.persisted_app_state == {"2": "ffffffffffff"}


async def test_k1_home_does_not_reuse_an_att_response_waiter(hass):
    from habluetooth.channels.att import ATT_WRITE_CMD, ATT_WRITE_RSP, ATTClient

    ctrl, runtime = await connect(hass, LAYOUTS[10][0], app="ictrl_k1", route="ictrl_k1:10")
    pdus = []

    async def send(pdu):
        pdus.append(pdu)
        if len(pdus) >= 2:
            # Only Home's late reply arrives at the first Stop. The rest reply normally.
            att.data_received(bytes([ATT_WRITE_RSP]))

    att = ATTClient(send)

    async def write(char, data, *, response):
        await (att.write if response else att.write_command)(char.handle, data)

    runtime.client.write_gatt_char.side_effect = write
    with virtual_clock():
        task = asyncio.create_task(ctrl.hold_control("home", 500))
        await asyncio.sleep(0.05)
        runtime.cancel_command.set()
        await task
    assert [pdu[0] for pdu in pdus] == [ATT_WRITE_CMD] * 6
    assert [pdu[3:].hex() for pdu in pdus] == [LAYOUTS[10][2], *([STOP] * 5)]


@pytest.mark.parametrize("bluez", [False, True])
async def test_k1_rechecks_response_only_home_on_each_link(hass, bluez):
    ctrl, _ = await connect(hass, LAYOUTS[10][0], app="ictrl_k1", route="ictrl_k1:10")
    assert "home" in ctrl.held_control_options
    owner, registry, rows, discover = await registered_buttons(hass, ctrl)
    home = rows["bed_ictrl_home"]
    original = registry.async_get(home.entity_id)
    assert home.available and original is not None
    ctrl.on_disconnect()

    # Keep layout 10 but disable Home. Even BlueZ can queue Stop behind the pending request.
    backend = None
    if bluez:
        backend = MagicMock(spec=pytest.importorskip("bleak.backends.bluezdbus.client").BleakClientBlueZDBus)
    other, runtime = await connect(hass, "0001", app="ictrl_k1", backend=backend)
    assert other.protocol_diagnostics["layout"] == 10
    owner.controller = owner.capability_controller = other
    discover({})
    await hass.async_block_till_done()
    assert registry.async_get(home.entity_id) == original
    assert not home.available and "held_control" not in home.extra_state_attributes
    assert other.held_control_options == ("main_up", "main_down")
    with pytest.raises(ServiceValidationError):
        await home.async_press()
    owner.async_execute_controller_command.assert_not_awaited()
    with pytest.raises(ServiceValidationError):
        await other.home()
    with pytest.raises(NotImplementedError):
        await other.hold_control("home", 50)
    assert written(runtime) == [QUERY]
    other.on_disconnect()
    restored, _ = await connect(hass, "0001", app="ictrl_k1", route="ictrl_k1:10")
    owner.controller = owner.capability_controller = restored
    discover({})
    await hass.async_block_till_done()
    assert registry.async_get(home.entity_id) == original
    assert home.available and home.extra_state_attributes["held_control"] == "home"


@pytest.mark.parametrize("ordinary", [False, True])
@pytest.mark.parametrize("fault", ["stall", "cancel", "replace", "stop_stall"])
async def test_k1_home_release_on_the_starting_link(hass, ordinary, fault):
    ctrl, runtime = await connect(hass, LAYOUTS[20][0], app="ictrl_k1", route="ictrl_k1:20")
    first = runtime.client
    ready = asyncio.Event()
    frames = []
    times = []

    async def interrupt(_char, data, *, response):
        frame = data.hex()
        frames.append(frame)
        times.append(round(clock.now * 1000))
        if frame != STOP:
            ready.set()
            if fault == "stall":
                await asyncio.Event().wait()
            if fault == "cancel":
                try:
                    await asyncio.Event().wait()
                finally:
                    await asyncio.sleep(0.020)  # STOP must wait for the backend to unwind.
        elif fault == "stop_stall" and frames.count(STOP) == 1:
            await asyncio.Event().wait()

    first.write_gatt_char.side_effect = interrupt
    button = next(s for s in ctrl.controller_button_specs if s.key == "ictrl_home")
    assert button.hold.control == "home"
    assert ctrl.execution.hold_for("home") == "latched"
    error = {"cancel": asyncio.CancelledError, "replace": BedNotConnectedError}.get(fault, TimeoutError)
    with virtual_clock() as clock, pytest.raises(error):
        task = asyncio.create_task(button.press_fn(ctrl) if ordinary else ctrl.hold_control("home", 50))
        await ready.wait()
        if fault == "cancel":
            task.cancel()
        if fault == "replace":
            await asyncio.sleep(0.025)
            first.is_connected = False
            ctrl.on_disconnect()
            runtime.client = MagicMock(write_gatt_char=AsyncMock())
        await task
    assert clock.now < 2
    assert frames == [LAYOUTS[20][2]] + ([] if fault == "replace" else [STOP] * 5)
    if fault == "replace":
        assert clock.now == pytest.approx(0.025)
        runtime.client.write_gatt_char.assert_not_awaited()
    else:
        assert times[1] == (20 if fault == "cancel" else 100 if ordinary else 50)


@pytest.mark.parametrize("end,stop_ms", [
    ("release", 50), ("shorten", 150), ("expiry", 750), ("ceiling", 10000),
])
async def test_k1_home_follows_live_lease(hass, end, stop_ms):
    ctrl, runtime = await connect(hass, LAYOUTS[20][0], app="ictrl_k1", route="ictrl_k1:20")
    scheduler = DeviceCommandScheduler("home")
    ready = asyncio.Event()
    events = []

    async def write(_char, data, *, response):
        events.append((round(clock.now * 1000), data.hex()))
        if data.hex() != STOP and end != "ceiling":
            ready.set()
            try:
                await asyncio.Event().wait()
            finally:
                events.append((round(clock.now * 1000), "settled"))
        ready.set()

    async def home(context):
        runtime.cancel_command = context.cancel_event
        await ctrl.hold_control("home", 1000)

    runtime.client.write_gatt_char.side_effect = write
    lease = HoldLease(owner="card", generation=1, action="home", duration_s=0.75)
    intent = CommandIntent(home, kind=CommandKind.HOLD, lease=lease)
    with virtual_clock() as clock:
        task = asyncio.create_task(scheduler.execute(intent))
        await ready.wait()
        await asyncio.sleep(0.05)
        if end == "release":
            await scheduler.async_release_hold("card", 1, on_release=lambda: True)
        elif end in ("shorten", "ceiling"):
            renewed = replace(lease, duration_s=0.1 if end == "shorten" else 12)
            assert scheduler.claim_hold(renewed, intent.resources) is HoldClaim.RENEW
        await task
    expected = [(0, LAYOUTS[20][2])]
    if end != "ceiling":
        expected.append((stop_ms, "settled"))
    assert events == [*expected, *((stop_ms + i * 50, STOP) for i in range(5))]
