"""iCtrl X1 through setup, control, persistence and link changes."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak import BleakError
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.app_profiles import per_side_profile
from custom_components.adjustable_bed.beds.ictrl_x1 import PENDING, ICtrlX1Controller
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.detection import (
    BED_TYPE_DISPLAY_NAMES,
    detect_bed_type_detailed,
)
from custom_components.adjustable_bed.errors import BedNotConnectedError
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices
from tests.form_helpers import finish_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.ictrl_x1_vectors import DIRECTIONS, LAYOUTS, MEMORIES, QUERY, STOP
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


async def test_manual_app_setup(hass):
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    flow.context = {}
    flow._finish_with_verify = AsyncMock()
    await flow.async_step_select_app()
    choice = BED_TYPE_DISPLAY_NAMES[const.BED_TYPE_ICTRL_X1]
    await flow.async_step_select_app({"bed_type": choice})
    result = await flow.async_step_manual_entry({"address": "AA:BB:CC:DD:EE:FF"})
    await finish_new_bed(flow, result)
    saved = flow._finish_with_verify.await_args.args[0]
    assert saved["bed_type"] == "ictrl_x1"
    assert saved["has_massage"] is False
    assert saved["motor_pulse_delay_ms"] == 50
    assert not per_side_profile("ictrl_x1", "auto").keys


async def connect(hass, *entry, address="11:22:33:44:55:66"):
    client = MagicMock(
        is_connected=True, services=FakeServices(case("ictrl_x1")[1]),
        write_gatt_char=AsyncMock(), stop_notify=AsyncMock(),
    )
    runtime = MagicMock(
        client=client, hass=hass, address=address, cancel_command=asyncio.Event(),
        motor_pulse_count=2, async_write_app_state=AsyncMock(),
    )
    ctrl = ICtrlX1Controller(runtime)

    async def subscribe(char, receive):
        assert written(runtime) == [QUERY]
        for value in entry:
            receive(char, bytearray.fromhex(value))

    client.start_notify = AsyncMock(side_effect=subscribe)
    await ctrl.async_on_connect(SimpleNamespace(client=client, async_start_notify=ctrl.start_notify))
    return ctrl, runtime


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


async def test_reconnect_updates_loaded_buttons(hass):
    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.button import async_setup_entry
    from custom_components.adjustable_bed.entity_sweep import async_sweep_after_setup
    from tests.test_controller_custom_entities import runtime_for

    fallback, _ = await connect(hass, "0001")
    runtime = runtime_for(hass, fallback)
    hass.data[const.DOMAIN] = {runtime.entry.entry_id: runtime}
    registry = er.async_get(hass)
    rows = {}

    def add(buttons):
        for button in buttons:
            rows[button.unique_id] = registry.async_get_or_create(
                "button", const.DOMAIN, button.unique_id, config_entry=runtime.entry,
            ).entity_id

    await async_setup_entry(hass, runtime.entry, add)
    async_sweep_after_setup(hass, runtime.entry, ("button",))
    assert not any(key.endswith("ictrl_home") for key in rows)
    memories = [entity for key, entity in rows.items() if "memory_" in key]
    assert len(memories) == 8
    discover = runtime.register_controller_state_callback.call_args.args[0]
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


@pytest.mark.parametrize("number", [0, 1, 2, 3, 4])
async def test_local_memories_save_and_reopen_on_every_supported_layout(hass, number):
    ctrl, runtime = await connect(hass, LAYOUTS[number][0])
    native = runtime.client.write_gatt_char
    with virtual_clock():
        for slot, (position, _) in MEMORIES.items():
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
    reopened, other = await connect(hass, LAYOUTS[number][0])
    reopened.restore_persisted_app_state({})
    reopened.restore_persisted_app_state(stored)
    for slot in MEMORIES:
        await reopened.preset_memory(slot)
    assert written(other) == [QUERY, *(recall for _, recall in MEMORIES.values())]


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
