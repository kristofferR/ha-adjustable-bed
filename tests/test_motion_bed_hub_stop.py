"""Physical hub STOP routing and profile registry retirement."""

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.adjustable_bed.beds.motion_bed.controller import STOP, MotionBedController
from custom_components.adjustable_bed.beds.motion_bed.protocol import (
    SOURCE_COMMANDS,
    build_thermal_gear,
)
from custom_components.adjustable_bed.const import (
    BED_TYPE_MOTION_BED,
    DOMAIN,
    SIDE_BOTH,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.services import async_register_services
from tests.test_motion_bed_controller import characteristic, client_for
from tests.test_motion_bed_lifecycle import real_coordinator
from tests.test_paired_setup import _paired_entry


async def cleanup(coord, *controllers):
    for ctrl in controllers:
        tasks = tuple(ctrl._tasks)
        await ctrl.stop_notify()
        await asyncio.gather(*tasks, return_exceptions=True)
    coord._cancel_disconnect_timer()
    await coord._command_scheduler.async_shutdown()


async def call(hass, coord, name, data=None, *, side=SIDE_BOTH):
    with patch(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        return_value=([(coord, side)], []),
    ):
        await hass.services.async_call(
            DOMAIN, name, {"device_id": "bed", **(data or {})}, blocking=True
        )


async def drain(ctrl):
    for _ in range(10):
        await asyncio.sleep(0)
        tasks = tuple(ctrl._tasks)
        if tasks:
            await asyncio.gather(*tasks)


def inventory(ctrl, client):
    frame = bytearray.fromhex("FFFFFFFF010027140000000000000000")
    frame[9], frame[12] = 10, 11
    client.start_notify.call_args.args[1](client.start_notify.call_args.args[0], frame)


@pytest.mark.parametrize(
    ("module", "change"),
    [
        ("motor", None),
        ("thermal", None),
        ("motor", "paired"),
        ("motor", "inventory"),
        ("thermal", "link"),
    ],
)
async def test_registered_hub_stop_preempts_startup_and_retries_on_its_owner(
    hass,
    monkeypatch,
    module,
    change,
):
    coord = await real_coordinator(hass, "TL-Q")
    controller, client = coord.controller, coord.client
    pair = peer = None
    if change == "paired":
        peer = await real_coordinator(hass, "QMS-IQ", address="AA:BB:CC:DD:EE:02")
        pair = PairedBedCoordinator(hass, _paired_entry(hass), {SIDE_LEFT: coord, SIDE_RIGHT: peer})
    await controller.start_notify()
    await async_register_services(hass)
    char, receive = client.start_notify.await_args.args
    paused, stop_started, finish_stop = asyncio.Event(), asyncio.Event(), asyncio.Event()
    thermal = module == "thermal"
    stop_frame = build_thermal_gear(4) if thermal else STOP
    real_sleep = asyncio.sleep

    async def sleep(delay):
        if delay == 0.4:
            if not paused.is_set():
                paused.set()
                await asyncio.Future()
            assert finish_stop.is_set() and not coord.command_scheduler.has_pending_stop
        elif delay == 2:
            await asyncio.Future()
        else:
            await real_sleep(0)

    async def write(_char, frame, **_kwargs):
        if frame == stop_frame:
            stop_started.set()
            await finish_stop.wait()

    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.motion_bed.controller.asyncio.sleep", sleep
    )
    client.write_gatt_char.side_effect = write

    def writes():
        return [attempt.args[1] for attempt in client.write_gatt_char.await_args_list]

    reply = bytearray.fromhex("FFFFFFFF010027140000000000000000")
    reply[15 if thermal else 9] = 12 if thermal else 10
    receive(char, reply)
    (startup,) = controller._tasks
    stop = None
    replacement = None
    try:
        async with asyncio.timeout(2):
            await paused.wait()
            stop = asyncio.create_task(
                call(hass, pair or coord, "stop_all", side=SIDE_LEFT if pair else SIDE_BOTH)
            )
            await stop_started.wait()
            assert writes() == [stop_frame]
            if change == "inventory":
                receive(char, bytearray.fromhex("FFFFFFFF01002714000000000B000000"))
                while controller.protocol_diagnostics["active_module"] != "air":
                    await real_sleep(0)
            elif change == "link":
                client.is_connected = False
                coord._on_disconnect(client)
                replacement = client_for(characteristic(79))
                coord._client = replacement

            finish_stop.set()
            await stop
            await asyncio.gather(startup, return_exceptions=change == "link")
            if change == "inventory":
                await drain(controller)
                assert writes() == [stop_frame, SOURCE_COMMANDS["QinangFragment:133"]]
            elif change == "link":
                assert startup.cancelled()
                assert writes() == [stop_frame]
                replacement.write_gatt_char.assert_not_awaited()
            elif thermal:
                assert writes()[:2] == [stop_frame, SOURCE_COMMANDS["LengnuanFragment:183"]]
                assert len(writes()) == 3 and writes()[2].startswith(
                    bytes.fromhex("FFFFFFFFFE140007")
                )
                assert controller._thermal_task is not None
            else:
                assert len(writes()) == 3 and writes()[1].startswith(
                    bytes.fromhex("FFFFFFFF01000111")
                )
                assert writes()[2] == SOURCE_COMMANDS["DiandongFragment:319"]
                if peer is not None:
                    peer.client.write_gatt_char.assert_not_awaited()
    finally:
        finish_stop.set()
        if stop is not None:
            await asyncio.gather(stop, return_exceptions=True)
        if pair is not None:
            await pair.async_shutdown()
        else:
            await cleanup(coord, controller)


@pytest.mark.parametrize(
    ("name", "module", "stop_after", "retire"),
    [
        (name, module, stop_after, False)
        for name, module in (
            ("TL-Q", "motor"),
            ("TL-Q", "thermal"),
            ("TL-B", "motor"),
            ("TL-W", "thermal"),
        )
        for stop_after in (1, 2)
    ]
    + [
        pytest.param("TL-W", "thermal", 0, False, id="standalone-stop-before-startup"),
        pytest.param("TL-W", "thermal", 1, True, id="standalone-replacement-during-stop"),
    ],
)
async def test_stop_at_startup_boundary(
    hass, monkeypatch, freezer, name, module, stop_after, retire
):
    coord = await real_coordinator(hass, name)
    controller, client = coord.controller, coord.client
    freezer.move_to(datetime(2026, 9, 30, 7, 45, tzinfo=UTC))
    await hass.config.async_set_time_zone("UTC")
    thermal = module == "thermal"
    stop_frame = build_thermal_gear(4) if thermal else STOP
    if thermal:
        full_startup = [
            bytes.fromhex("FFFFFFFFFE1000000000000000AA4D8B"),
            bytes.fromhex("FFFFFFFFFE14000700002609300745000300D550"),
        ]
    else:
        full_startup = [
            bytes.fromhex("FFFFFFFF0100011107450003260930BD04"),
            bytes.fromhex("FFFFFFFF01002A14000000000000000000003B04"),
        ]

    real_sleep = asyncio.sleep
    stop = None
    frames = []
    poll_after_clock = []
    replacement = client_for(characteristic(79)) if retire else None
    retired_tasks = ()

    async def sleep(delay):
        if delay == 2:
            poll_after_clock.append(full_startup[-1] in frames)
            await asyncio.Future()
        await real_sleep(0)

    async def write(_char, frame, **_kwargs):
        nonlocal stop, retired_tasks
        frames.append(frame)
        if len(frames) == stop_after:
            # Reserve the STOP in this turn, just as the GATT write returns.
            stop = coord.admit_stop_command()
        if frame == stop_frame and replacement is not None:
            retired_tasks = tuple(controller._tasks)
            client.is_connected = False
            coord._on_disconnect(client)
            coord._client = replacement

    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.motion_bed.controller.asyncio.sleep", sleep
    )
    client.write_gatt_char.side_effect = write
    if name == "TL-Q":
        await controller.start_notify()
        char, receive = client.start_notify.await_args.args
        reply = bytearray.fromhex("FFFFFFFF010027140000000000000000")
        reply[15 if thermal else 9] = 12 if thermal else 10
        receive(char, reply)
        (startup,) = controller._tasks
    else:
        controller._startup = MotionBedController._startup.__get__(controller)

        async def connect() -> None:
            nonlocal stop
            # A cold command prepares notifications while it owns both lanes.
            async with coord._command_lock, coord._lock:
                if stop_after == 0:
                    stop = coord.admit_stop_command()
                await controller.start_notify()

        startup = asyncio.create_task(connect())
    try:
        async with asyncio.timeout(2):
            await startup
            assert stop is not None
            await stop
            await asyncio.gather(
                *(t for t in controller._tasks if t is not controller._thermal_task)
            )
            await asyncio.gather(*retired_tasks, return_exceptions=True)
        retry = full_startup if stop_after < len(full_startup) and not retire else []
        assert frames == [*full_startup[:stop_after], stop_frame, *retry]
        if name == "TL-Q":
            assert module in controller._started_modules
        assert poll_after_clock == ([True] if thermal and not retire else [])
        if replacement is not None:
            assert retired_tasks and all(task.cancelled() for task in retired_tasks)
            replacement.write_gatt_char.assert_not_awaited()
    finally:
        if stop is not None:
            await asyncio.gather(stop, return_exceptions=True)
        await cleanup(coord, controller)


@pytest.mark.parametrize("module", ["motor", "thermal"])
async def test_stop_admitted_before_first_hub_inventory(hass, monkeypatch, module):
    coord = await real_coordinator(hass, "TL-Q")
    controller, client = coord.controller, coord.client
    await controller.start_notify()
    char, receive = client.start_notify.await_args.args
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.motion_bed.controller.asyncio.sleep", AsyncMock()
    )
    controller._thermal_poll = AsyncMock()
    thermal = module == "thermal"
    reply = bytearray.fromhex("FFFFFFFF010027140000000000000000")
    reply[15 if thermal else 9] = 12 if thermal else 10
    stop = coord.admit_stop_command()
    try:
        receive(char, reply)
        async with asyncio.timeout(2):
            await stop
            await drain(controller)
        frames = [attempt.args[1] for attempt in client.write_gatt_char.await_args_list]
        assert len(frames) == 3 and frames[0] == (build_thermal_gear(4) if thermal else STOP)
        assert module in controller._started_modules
    finally:
        await cleanup(coord, controller)


async def test_hub_restarts_thermal_poll_after_selected_air_module_disappears(hass, monkeypatch):
    coord = await real_coordinator(hass, "TL-Q")
    controller, client = coord.controller, coord.client
    await controller.start_notify()
    char, receive = client.start_notify.await_args.args
    real_sleep = asyncio.sleep

    async def sleep(delay):
        if delay == 2:
            await asyncio.Future()
        await real_sleep(0)

    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.motion_bed.controller.asyncio.sleep", sleep
    )

    async def report(frame):
        receive(char, bytearray.fromhex(frame))
        await asyncio.gather(*(t for t in controller._tasks if t is not controller._thermal_task))

    try:
        async with asyncio.timeout(2):
            await report("FFFFFFFF01002714000000000B00000C")
            await coord.async_execute_controller_command(
                lambda c: c.set_motion_bed_surface("thermal")
            )
            await report("FFFFFFFF01002714000000000B00000C")
            first_poll = controller._thermal_task
            assert first_poll and not first_poll.done()
            await coord.async_execute_controller_command(lambda c: c.set_motion_bed_surface("air"))
            await report("FFFFFFFF01002714000000000000000C")
            assert first_poll.cancelled()
            assert controller._thermal_task is not first_poll
            assert controller._thermal_task and not controller._thermal_task.done()
            assert coord._command_connection_holds == 1
            frames = [attempt.args[1] for attempt in client.write_gatt_char.await_args_list]
            assert frames[-2] == SOURCE_COMMANDS["LengnuanFragment:183"]
            assert frames[-1].startswith(bytes.fromhex("FFFFFFFFFE140007"))
    finally:
        await cleanup(coord, controller)


@pytest.mark.parametrize("stage", ["same_session", "pending_inventory", "fresh_inventory"])
async def test_registered_hub_stop_preserves_air_choice_across_factory(hass, stage, monkeypatch):
    coord = await real_coordinator(hass, "TL-Q")
    old = coord.controller
    await old.start_notify()
    await async_register_services(hass)
    inventory(old, coord.client)
    await drain(old)
    await call(
        hass, coord, "motion_bed_air_setting", {"mode": 3, "gear": 8, "timer": 2, "confirmed": True}
    )
    await drain(old)
    assert old.protocol_diagnostics["active_module"] == "air"
    ctrl = old
    history = {"before_disconnect": old.protocol_diagnostics["active_module"]}
    try:
        if stage != "same_session":
            coord.cache_capability_controller()
            oldclient = coord.client
            oldclient.is_connected = False
            coord._on_disconnect(oldclient)
            coord._client = client_for(characteristic(79))
            ctrl = await create_controller(coord, BED_TYPE_MOTION_BED, None, coord.client)
            coord._controller = ctrl
            await ctrl.start_notify()
            history["factory_active"] = ctrl.protocol_diagnostics["active_module"]
            history["inventory_pending"] = ctrl.protocol_diagnostics["air_module_present"] is None
            if stage == "fresh_inventory":
                inventory(ctrl, coord.client)
                await drain(ctrl)
        coord.client.write_gatt_char.reset_mock()
        await call(hass, coord, "stop_all")
        frames = [c.args[1] for c in coord.client.write_gatt_char.await_args_list]
        observed = {
            **history,
            "current_active": ctrl.protocol_diagnostics["active_module"],
            "stop_frames": [f.hex() for f in frames],
            "expected_air_stop": SOURCE_COMMANDS["QinangFragment:302"].hex(),
            "motor_stop": STOP.hex(),
            "physical_address": coord.address,
        }
        assert frames == [SOURCE_COMMANDS["QinangFragment:302"]], observed
    finally:
        await cleanup(coord, *({old, ctrl}))


@pytest.mark.parametrize("platform", ["sensor", "binary_sensor"])
@pytest.mark.parametrize("replacement", ["same_motion", "different_protocol"])
async def test_telemetry_retirement_preserves_active_customization_and_other_runtime(
    hass, platform, replacement
):
    from homeassistant.const import Platform
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.beds.solace.controller import SolaceController
    from custom_components.adjustable_bed.const import CONF_PAIR_MODE, PAIR_MODE_SINGLE_ADDRESS
    from custom_components.adjustable_bed.paired_coordinator import SingleAddressPairedCoordinator
    from tests.test_entity_sweep import async_setup_platforms_and_sweep
    from tests.test_paired_setup import _paired_entry

    coord = await real_coordinator(hass, "TL-Q")
    ctrl = coord.controller
    entry = _paired_entry(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, **coord.entry.data, CONF_PAIR_MODE: PAIR_MODE_SINGLE_ADDRESS}
    )
    pair = SingleAddressPairedCoordinator(hass, entry, coord)
    left, right = pair._children["left"], pair._children["right"]
    registry = er.async_get(hass)
    spec = (
        ctrl.controller_state_sensor_specs[0]
        if platform == "sensor"
        else ctrl.controller_state_binary_sensor_specs[0]
    )
    key = spec.key
    active = registry.async_get_or_create(
        platform, DOMAIN, left.entity_unique_id(key), config_entry=entry
    )
    active = registry.async_update_entity(
        active.entity_id, name="My telemetry", disabled_by=er.RegistryEntryDisabler.USER
    )
    opposite = registry.async_get_or_create(
        platform, DOMAIN, right.entity_unique_id(key), config_entry=entry
    )
    retired = registry.async_get_or_create(
        platform, DOMAIN, left.entity_unique_id("motion_bed_retired_test"), config_entry=entry
    )
    other_entry = MockConfigEntry(domain=DOMAIN, data={})
    other_entry.add_to_hass(hass)
    unrelated = registry.async_get_or_create(
        platform, DOMAIN, "other_" + active.unique_id, config_entry=other_entry
    )
    other_platform = registry.async_get_or_create(
        platform, "unrelated", active.unique_id, config_entry=entry
    )
    other_domain = registry.async_get_or_create(
        "switch", DOMAIN, active.unique_id, config_entry=entry
    )
    if replacement == "different_protocol":
        coord._controller = SolaceController(coord)
    try:
        entities = await async_setup_platforms_and_sweep(hass, entry, pair, (Platform(platform),))
        assert registry.async_get(retired.entity_id) is None
        if replacement == "same_motion":
            assert active.unique_id in {entity.unique_id for entity in entities}
            assert registry.async_get(active.entity_id) == active
            assert registry.async_get(opposite.entity_id) == opposite
            assert ctrl._state.motor_module_present is None
        else:
            assert registry.async_get(active.entity_id) is None
            assert registry.async_get(opposite.entity_id) is None
        for row in (unrelated, other_platform, other_domain):
            assert registry.async_get(row.entity_id) == row
        coord.client.write_gatt_char.assert_not_awaited()
    finally:
        await cleanup(coord, ctrl)




@pytest.mark.parametrize("change", ["address", "profile", "absent", "unknown"])
async def test_hub_stop_rejects_unvalidated_route_without_any_fallback_write(hass, change):
    from dataclasses import replace

    from custom_components.adjustable_bed.beds.motion_bed.controller import MotionBedController
    from custom_components.adjustable_bed.beds.motion_bed.models import select_motion_bed

    coord = await real_coordinator(hass, "TL-Q")
    old = coord.controller
    old._state = replace(old._state, air_module_present=True)
    await old.set_motion_bed_surface("air")
    await drain(old)
    ctrl = old
    try:
        if change == "address":
            coord._address = "AA:BB:CC:DD:EE:99"
        if change == "profile":
            selection = select_motion_bed("other TL-Q")
        else:
            selection = old.selection
        if change == "unknown":
            old._active_module = None
            old._remembered_module = None
        ctrl = MotionBedController(coord, selection=selection)
        coord._controller = ctrl
        ctrl._startup = AsyncMock()
        await ctrl.async_discover_capabilities()
        if change == "absent":
            ctrl._state = replace(ctrl._state, air_module_present=False)
        coord.client.write_gatt_char.reset_mock()
        with pytest.raises(ValueError):
            await ctrl.stop_all()
        coord.client.write_gatt_char.assert_not_awaited()
    finally:
        await cleanup(coord, *({old, ctrl}))


@pytest.mark.parametrize("fresh_inventory", [False, True])
async def test_registered_thermal_stop_keeps_same_physical_choice_after_reconnect(
    hass, fresh_inventory
):
    coord = await real_coordinator(hass, "TL-Q")
    old = coord.controller
    old._module_startup = AsyncMock()
    await old.start_notify()
    await async_register_services(hass)

    def report(client):
        frame = bytearray.fromhex("FFFFFFFF01002714000000000000000C")
        frame[9] = 10
        client.start_notify.call_args.args[1](client.start_notify.call_args.args[0], frame)

    report(coord.client)
    await drain(old)
    await coord.async_execute_controller_command(lambda c: c.set_motion_bed_surface("thermal"))
    await drain(old)
    coord.cache_capability_controller()
    oldclient = coord.client
    oldclient.is_connected = False
    coord._on_disconnect(oldclient)
    coord._client = client_for(characteristic(79))
    ctrl = await create_controller(coord, BED_TYPE_MOTION_BED, None, coord.client)
    ctrl._module_startup = AsyncMock()
    coord._controller = ctrl
    try:
        await ctrl.start_notify()
        if fresh_inventory:
            report(coord.client)
            await drain(ctrl)
        coord.client.write_gatt_char.reset_mock()
        await call(hass, coord, "stop_all")
        assert [c.args[1] for c in coord.client.write_gatt_char.await_args_list] == [
            build_thermal_gear(4)
        ]
    finally:
        await cleanup(coord, old, ctrl)


@pytest.mark.parametrize("explicit_motor_choice", [False, True])
async def test_absent_selected_module_does_not_invent_a_default_motor_stop(
    hass, explicit_motor_choice
):
    from dataclasses import replace

    coord = await real_coordinator(hass, "TL-Q")
    ctrl = coord.controller
    ctrl._module_startup = AsyncMock()
    ctrl._state = replace(ctrl._state, air_module_present=True, motor_module_present=True)
    await ctrl.set_motion_bed_surface("air")
    await drain(ctrl)
    ctrl._state = replace(ctrl._state, air_module_present=False)
    await ctrl._start_present_modules()
    assert ctrl._active_module == "motor" and ctrl._remembered_module == "air"
    try:
        coord.client.write_gatt_char.reset_mock()
        if explicit_motor_choice:
            await ctrl.set_motion_bed_surface("motor")
            await ctrl.stop_all()
            assert [c.args[1] for c in coord.client.write_gatt_char.await_args_list] == [STOP]
        else:
            with pytest.raises(ValueError):
                await ctrl.stop_all()
            coord.client.write_gatt_char.assert_not_awaited()
    finally:
        await cleanup(coord, ctrl)


